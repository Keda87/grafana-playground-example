import json
import sqlite3

import httpx
from fastapi.testclient import TestClient

from order_service.main import app


class Services:
    def __init__(self, *, inventory_status=200, payment_status=200):
        self.inventory_status = inventory_status
        self.payment_status = payment_status
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, request.url.path, body, request.headers.get("x-service-secret")))
        if request.url.path == "/reservations" and request.method == "POST":
            return httpx.Response(self.inventory_status, json={"status": "reserved"})
        if request.url.path.startswith("/reservations/"):
            return httpx.Response(200, json={"status": "released"})
        if request.url.path == "/payments/charge":
            return httpx.Response(self.payment_status, json={"status": "failed" if self.payment_status != 200 else "charged"})
        if request.url.path.endswith("/refund"):
            return httpx.Response(200, json={"status": "refunded"})
        raise AssertionError(f"unexpected downstream request: {request.method} {request.url}")


def client(tmp_path, services):
    app.dependency_overrides.clear()
    app.state.db_path = str(tmp_path / "orders.db")
    app.state.service_secret = "test-secret"
    app.state.inventory_url = "http://inventory"
    app.state.payment_url = "http://payment"
    app.state.transport = httpx.MockTransport(services)
    return TestClient(app)


def order_state(path):
    with sqlite3.connect(path) as db:
        return db.execute("SELECT status FROM orders").fetchone()[0]


def test_completed_order_is_persisted_and_forwards_contract(tmp_path):
    services = Services()
    with client(tmp_path, services) as c:
        response = c.post("/orders", json={"sku": "widget", "quantity": 1})
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert order_state(tmp_path / "orders.db") == "completed"
    assert services.calls[0][2] == {"order_id": response.json()["order_id"], "sku": "widget", "quantity": 1, "slow": False}
    assert services.calls[0][3] == "test-secret"


def test_failed_payment_releases_inventory(tmp_path):
    services = Services(payment_status=200)
    def failed_charge(request):
        if request.url.path == "/payments/charge":
            services.calls.append((request.method, request.url.path, json.loads(request.content), request.headers.get("x-service-secret")))
            return httpx.Response(200, json={"status": "failed"})
        return services(request)
    with client(tmp_path, failed_charge) as c:
        response = c.post("/orders", json={"sku": "widget", "quantity": 1})
    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert any(method == "DELETE" and path.startswith("/reservations/") for method, path, *_ in services.calls)
    assert order_state(tmp_path / "orders.db") == "failed"


def test_finalize_failure_refunds_and_releases_inventory(tmp_path):
    services = Services()
    with client(tmp_path, services) as c:
        response = c.post("/orders", json={"sku": "widget", "quantity": 1, "simulate_finalize_failure": True})
    assert response.json()["status"] == "failed"
    paths = [call[1] for call in services.calls]
    assert any(path.endswith("/refund") for path in paths)
    assert any(call[0] == "DELETE" for call in services.calls)


def test_supported_skus_are_accepted_and_unknown_sku_rejected(tmp_path):
    services = Services()
    with client(tmp_path, services) as c:
        supported = c.post("/orders", json={"sku": "sku-50", "quantity": 1})
        unsupported = c.post("/orders", json={"sku": "sku-51", "quantity": 1})
    assert supported.status_code == 200
    assert supported.json()["status"] == "completed"
    assert services.calls[0][2]["sku"] == "sku-50"
    assert unsupported.status_code == 422

def test_health_and_metrics_are_available(tmp_path):
    with client(tmp_path, Services()) as c:
        assert c.get("/health").status_code == 200
        metrics = c.get("/metrics")
    assert metrics.status_code == 200
    assert "orders_total" in metrics.text
    assert "sagas_in_progress" in metrics.text
