import time

from fastapi.testclient import TestClient

from inventory_service.main import app


def test_reserve_stock_release_and_idempotency(tmp_path, monkeypatch):
    monkeypatch.setenv("INVENTORY_DB_PATH", str(tmp_path / "inventory.db"))
    monkeypatch.setenv("SERVICE_SECRET", "test-secret")
    client = TestClient(app)
    headers = {"X-Service-Secret": "test-secret"}

    reserved = client.post(
        "/reservations",
        json={"order_id": "order-1", "sku": "widget", "quantity": 7},
        headers=headers,
    )
    assert reserved.status_code == 200
    assert reserved.json() == {"status": "reserved"}

    insufficient = client.post(
        "/reservations",
        json={"order_id": "order-2", "sku": "widget", "quantity": 10001},
        headers=headers,
    )
    assert insufficient.status_code == 409

    assert 'inventory_stock_units{sku="widget"} 9993.0' in client.get("/metrics").text
    assert client.delete("/reservations/order-1", headers=headers).json() == {"status": "released"}
    assert client.delete("/reservations/order-1", headers=headers).json() == {"status": "already_released"}
    assert 'inventory_stock_units{sku="widget"} 10000.0' in client.get("/metrics").text


def test_inventory_exposes_stock_for_50_supported_skus(tmp_path, monkeypatch):
    monkeypatch.setenv("INVENTORY_DB_PATH", str(tmp_path / "inventory.db"))
    client = TestClient(app)
    metrics = client.get("/metrics").text
    assert 'inventory_stock_units{sku="widget"} 10000.0' in metrics
    assert 'inventory_stock_units{sku="sku-01"} 10000.0' in metrics
    assert 'inventory_stock_units{sku="sku-50"} 10000.0' in metrics
    assert sum(line.startswith("inventory_stock_units{") for line in metrics.splitlines()) == 51


def test_auth_validation_and_slow_processing(tmp_path, monkeypatch):
    monkeypatch.setenv("INVENTORY_DB_PATH", str(tmp_path / "inventory.db"))
    monkeypatch.setenv("SERVICE_SECRET", "test-secret")
    client = TestClient(app)
    payload = {"order_id": "order-slow", "sku": "widget", "quantity": 1, "slow": True}

    assert client.post("/reservations", json=payload).status_code == 401
    started = time.monotonic()
    response = client.post("/reservations", json=payload, headers={"X-Service-Secret": "test-secret"})
    elapsed = time.monotonic() - started
    assert response.status_code == 200
    assert elapsed >= 2
    assert client.get("/health").status_code == 200
