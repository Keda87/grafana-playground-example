import hmac
import os
import sqlite3
import time
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, Header, HTTPException, Request, Response
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, Field

app = FastAPI()

registry = CollectorRegistry()
stock_units = Gauge("inventory_stock_units", "Available units by SKU", ["sku"], registry=registry)
active_reservations = Gauge("inventory_reservations_active", "Active reservations", registry=registry)
reservation_results = Counter("inventory_reservations_total", "Reservation attempts", ["result"], registry=registry)
http_requests = Counter("http_server_requests_total", "HTTP requests", ["method", "route", "status"], registry=registry)
http_duration = Histogram("http_server_request_duration_seconds", "HTTP request duration", ["method", "route", "status"], registry=registry)
DEFAULT_SKUS = ("widget", *(f"sku-{number:02d}" for number in range(1, 51)))

_db_lock = Lock()


def _connect() -> sqlite3.Connection:
    path = os.environ.get("INVENTORY_DB_PATH", "/data/inventory.db")
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30)
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("CREATE TABLE IF NOT EXISTS stock (sku TEXT PRIMARY KEY, units INTEGER NOT NULL)")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS reservations (order_id TEXT PRIMARY KEY, sku TEXT NOT NULL, quantity INTEGER NOT NULL, active INTEGER NOT NULL)"
    )
    connection.executemany(
        "INSERT OR IGNORE INTO stock (sku, units) VALUES (?, 10000)",
        ((sku,) for sku in DEFAULT_SKUS),
    )
    connection.commit()
    return connection


def _authenticate(secret: str | None) -> None:
    expected = os.environ.get("SERVICE_SECRET", "")
    if not expected or secret is None or not hmac.compare_digest(secret, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


class Reservation(BaseModel):
    order_id: str = Field(min_length=1)
    sku: str = Field(min_length=1)
    quantity: int = Field(gt=0)
    slow: bool = False


@app.middleware("http")
async def collect_http_metrics(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    route_label = getattr(route, "path", "unmatched")
    labels = (request.method, route_label, str(response.status_code))
    http_requests.labels(*labels).inc()
    http_duration.labels(*labels).observe(time.perf_counter() - started)
    return response


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    with _db_lock, _connect() as connection:
        active_reservations.set(connection.execute("SELECT COUNT(*) FROM reservations WHERE active = 1").fetchone()[0])
        for sku, units in connection.execute("SELECT sku, units FROM stock"):
            stock_units.labels(sku=sku).set(units)
    return Response(generate_latest(registry), media_type="text/plain; version=0.0.4; charset=utf-8")


@app.post("/reservations")
def reserve(payload: Reservation, x_service_secret: str | None = Header(default=None)):
    _authenticate(x_service_secret)
    if payload.slow:
        time.sleep(2)
    with _db_lock, _connect() as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute(
                "SELECT active FROM reservations WHERE order_id = ?", (payload.order_id,)
            ).fetchone()
            if prior is not None:
                if prior[0]:
                    raise HTTPException(status_code=409, detail="Reservation already exists")
                raise HTTPException(status_code=409, detail="Order was already released")
            row = connection.execute("SELECT units FROM stock WHERE sku = ?", (payload.sku,)).fetchone()
            if row is None or row[0] < payload.quantity:
                reservation_results.labels("insufficient").inc()
                raise HTTPException(status_code=409, detail="Insufficient stock")
            connection.execute("UPDATE stock SET units = units - ? WHERE sku = ?", (payload.quantity, payload.sku))
            connection.execute(
                "INSERT INTO reservations (order_id, sku, quantity, active) VALUES (?, ?, ?, 1)",
                (payload.order_id, payload.sku, payload.quantity),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    reservation_results.labels("reserved").inc()
    return {"status": "reserved"}


@app.delete("/reservations/{order_id}")
def release(order_id: str, x_service_secret: str | None = Header(default=None)):
    _authenticate(x_service_secret)
    with _db_lock, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT sku, quantity, active FROM reservations WHERE order_id = ?", (order_id,)
        ).fetchone()
        if row is None or not row[2]:
            connection.commit()
            return {"status": "already_released"}
        connection.execute("UPDATE stock SET units = units + ? WHERE sku = ?", (row[1], row[0]))
        connection.execute("UPDATE reservations SET active = 0 WHERE order_id = ?", (order_id,))
        connection.commit()
    return {"status": "released"}
