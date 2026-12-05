import hmac
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import time
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from prometheus_client import (  # type: ignore[import-untyped]
    CollectorRegistry,
    Counter,
    REGISTRY as DEFAULT_REGISTRY,
    Histogram,
    generate_latest,
)
from starlette.middleware.base import BaseHTTPMiddleware


registry = CollectorRegistry()
REGISTRY = DEFAULT_REGISTRY
payment_attempts = Counter("payment_attempts_total", "Payment attempts", ["result"], registry=registry)
payment_refunds = Counter("payment_refunds_total", "Payment refunds", ["result"], registry=registry)
http_requests = Counter(
    "http_server_requests_total", "HTTP requests", ["method", "route", "status"], registry=registry
)
http_duration = Histogram(
    "http_server_request_duration_seconds",
    "HTTP request duration",
    ["method", "route", "status"],
    registry=registry,
)


def connect() -> sqlite3.Connection:
    path = os.getenv("PAYMENT_DB_PATH", "/data/payments.db")
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS payments ("
        "order_id TEXT PRIMARY KEY, amount REAL NOT NULL, status TEXT NOT NULL)"
    )
    return connection


@asynccontextmanager
async def lifespan(_: FastAPI):
    with connect():
        pass
    yield


class ChargeRequest(BaseModel):
    order_id: str = Field(min_length=1)
    amount: float = Field(gt=0)
    simulate_failure: bool


def authenticate(secret: Annotated[str | None, Header(alias="X-Service-Secret")] = None) -> None:
    expected = os.getenv("SERVICE_SECRET", "")
    if secret is None or not hmac.compare_digest(secret, expected):
        raise HTTPException(status_code=401, detail="Invalid service secret")


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        started = __import__("time").perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        route_name = getattr(route, "path", "unmatched")
        labels = (request.method, route_name, str(response.status_code))
        http_requests.labels(*labels).inc()
        http_duration.labels(*labels).observe(__import__("time").perf_counter() - started)
        return response


app = FastAPI(lifespan=lifespan)
app.add_middleware(MetricsMiddleware)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(registry), media_type="text/plain; version=0.0.4; charset=utf-8")


@app.post("/payments/charge", dependencies=[Depends(authenticate)])
def charge(payment: ChargeRequest) -> dict[str, str]:
    status = "failed" if payment.simulate_failure else "charged"
    if not payment.simulate_failure:
        with connect() as connection:
            connection.execute(
                "INSERT INTO payments (order_id, amount, status) VALUES (?, ?, ?) "
                "ON CONFLICT(order_id) DO NOTHING",
                (payment.order_id, payment.amount, status),
            )
    payment_attempts.labels(result=status).inc()
    return {"status": status}


@app.post("/payments/{order_id}/refund", dependencies=[Depends(authenticate)])
def refund(order_id: str) -> dict[str, str]:
    with connect() as connection:
        row = connection.execute(
            "SELECT status FROM payments WHERE order_id = ?", (order_id,)
        ).fetchone()
        if row is None or row[0] not in ("charged", "refunded"):
            payment_refunds.labels(result="failed").inc()
            raise HTTPException(status_code=404, detail="No charged payment found")
        if row[0] == "charged":
            connection.execute(
                "UPDATE payments SET status = ? WHERE order_id = ? AND status = ?",
                ("refunded", order_id, "charged"),
            )
    payment_refunds.labels(result="refunded").inc()
    return {"status": "refunded"}
