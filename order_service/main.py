import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from typing import Any
from uuid import uuid4

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field
from starlette.responses import Response as StarletteResponse


class OrderRequest(BaseModel):
    sku: str
    quantity: int = Field(gt=0)
    slow_inventory: bool = False
    simulate_payment_failure: bool = False
    simulate_finalize_failure: bool = False


SUPPORTED_SKUS = frozenset(f"sku-{number:02d}" for number in range(1, 51))
SUPPORTED_SKUS = SUPPORTED_SKUS | {"widget"}

registry = CollectorRegistry()
orders_total = Counter("orders_total", "Orders by outcome", ["result"], registry=registry)
sagas_in_progress = Gauge("sagas_in_progress", "Sagas currently running", registry=registry)
saga_duration_seconds = Histogram("saga_duration_seconds", "Total saga duration", ["result"], registry=registry)
saga_step_duration_seconds = Histogram("saga_step_duration_seconds", "Saga step duration", ["step"], registry=registry)
saga_compensations_total = Counter("saga_compensations_total", "Compensation outcomes", ["step", "result"], registry=registry)
http_server_requests_total = Counter("http_server_requests_total", "HTTP requests", ["method", "route", "status"], registry=registry)
http_server_request_duration_seconds = Histogram("http_server_request_duration_seconds", "HTTP request duration", ["method", "route", "status"], registry=registry)


@asynccontextmanager
async def lifespan(_: FastAPI) -> Any:
    _config()
    _initialize()
    yield None


app = FastAPI(lifespan=lifespan)


def _config() -> tuple[str, str, str, str]:
    secret = getattr(app.state, "service_secret", os.getenv("SERVICE_SECRET", ""))
    inventory = getattr(app.state, "inventory_url", os.getenv("INVENTORY_URL", ""))
    payment = getattr(app.state, "payment_url", os.getenv("PAYMENT_URL", ""))
    path = getattr(app.state, "db_path", os.getenv("ORDER_DB_PATH", "/data/orders.db"))
    if not secret or not inventory or not payment:
        raise RuntimeError("SERVICE_SECRET, INVENTORY_URL, and PAYMENT_URL are required")
    return secret, inventory.rstrip("/"), payment.rstrip("/"), path


def _initialize() -> None:
    with closing(sqlite3.connect(_config()[3])) as db:
        db.execute("CREATE TABLE IF NOT EXISTS orders (order_id TEXT PRIMARY KEY, sku TEXT NOT NULL, quantity INTEGER NOT NULL, status TEXT NOT NULL)")
        db.commit()




def _call(client: httpx.Client, method: str, url: str, *, headers: dict[str, str], json: dict[str, Any] | None = None) -> dict[str, Any]:
    response = client.request(method, url, headers=headers, json=json)
    response.raise_for_status()
    return response.json()


def _persist(order_id: str, sku: str, quantity: int, status: str, insert: bool = False) -> None:
    with closing(sqlite3.connect(_config()[3])) as db:
        if insert:
            db.execute("INSERT INTO orders (order_id, sku, quantity, status) VALUES (?, ?, ?, ?)", (order_id, sku, quantity, status))
        else:
            db.execute("UPDATE orders SET status = ? WHERE order_id = ?", (status, order_id))
        db.commit()


def _compensate(client: httpx.Client, secret: str, inventory: str, payment: str, order_id: str, refund: bool) -> bool:
    failed = False
    if refund:
        try:
            with saga_step_duration_seconds.labels("refund").time():
                _call(client, "POST", f"{payment}/payments/{order_id}/refund", headers={"X-Service-Secret": secret})
            saga_compensations_total.labels("refund", "success").inc()
        except Exception:
            failed = True
            saga_compensations_total.labels("refund", "failure").inc()
    try:
        with saga_step_duration_seconds.labels("release").time():
            _call(client, "DELETE", f"{inventory}/reservations/{order_id}", headers={"X-Service-Secret": secret})
        saga_compensations_total.labels("release", "success").inc()
    except Exception:
        failed = True
        saga_compensations_total.labels("release", "failure").inc()
    return failed


@app.middleware("http")
async def instrument_http(request: Request, call_next: Callable[..., Any]) -> StarletteResponse:
    started = time.perf_counter()
    response = await call_next(request)
    route_name = getattr(request.scope.get("route"), "path", "unmatched")
    status = str(response.status_code)
    http_server_requests_total.labels(request.method, route_name, status).inc()
    http_server_request_duration_seconds.labels(request.method, route_name, status).observe(time.perf_counter() - started)
    return response


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(registry), media_type="text/plain; version=0.0.4; charset=utf-8")


@app.post("/orders")
def create_order(payload: OrderRequest) -> dict[str, str]:
    if payload.sku not in SUPPORTED_SKUS:
        raise HTTPException(status_code=422, detail="unsupported sku")
    secret, inventory, payment, _ = _config()
    order_id = str(uuid4())
    _persist(order_id, payload.sku, payload.quantity, "pending", insert=True)
    started = time.perf_counter()
    outcome = "failed"
    reserved = False
    charged = False
    sagas_in_progress.inc()
    try:
        with httpx.Client(timeout=3.0, transport=getattr(app.state, "transport", None)) as client:
            try:
                with saga_step_duration_seconds.labels("reserve").time():
                    _call(client, "POST", f"{inventory}/reservations", headers={"X-Service-Secret": secret}, json={"order_id": order_id, "sku": payload.sku, "quantity": payload.quantity, "slow": payload.slow_inventory})
                reserved = True
                with saga_step_duration_seconds.labels("charge").time():
                    charge = _call(client, "POST", f"{payment}/payments/charge", headers={"X-Service-Secret": secret}, json={"order_id": order_id, "amount": float(payload.quantity), "simulate_failure": payload.simulate_payment_failure})
                charged = charge.get("status") == "charged"
                if not charged:
                    raise RuntimeError("payment failed")
                if payload.simulate_finalize_failure:
                    raise RuntimeError("simulated finalize failure")
                outcome = "completed"
            except Exception:
                if reserved and _compensate(client, secret, inventory, payment, order_id, charged):
                    outcome = "compensation_failed"
        _persist(order_id, payload.sku, payload.quantity, outcome)
        return {"order_id": order_id, "status": outcome}
    finally:
        sagas_in_progress.dec()
        saga_duration_seconds.labels(outcome).observe(time.perf_counter() - started)
        orders_total.labels(outcome).inc()
