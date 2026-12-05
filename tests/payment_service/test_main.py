import importlib

from fastapi.testclient import TestClient


def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("PAYMENT_DB_PATH", str(tmp_path / "payments.db"))
    monkeypatch.setenv("SERVICE_SECRET", "test-secret")
    import payment_service.main as main

    main = importlib.reload(main)
    return TestClient(main.app), main


def test_charge_failure_is_not_refundable(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    headers = {"X-Service-Secret": "test-secret"}

    charged = client.post(
        "/payments/charge",
        headers=headers,
        json={"order_id": "failed-order", "amount": 12.5, "simulate_failure": True},
    )
    refund = client.post("/payments/failed-order/refund", headers=headers)

    assert charged.status_code == 200
    assert charged.json() == {"status": "failed"}
    assert refund.status_code == 404


def test_charge_persists_and_refund_is_idempotent(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    headers = {"X-Service-Secret": "test-secret"}
    charge = client.post(
        "/payments/charge",
        headers=headers,
        json={"order_id": "order-1", "amount": 12.5, "simulate_failure": False},
    )

    first = client.post("/payments/order-1/refund", headers=headers)
    second = client.post("/payments/order-1/refund", headers=headers)

    assert charge.json() == {"status": "charged"}
    assert first.json() == second.json() == {"status": "refunded"}
    assert first.status_code == second.status_code == 200


def test_internal_routes_require_secret_and_metrics_are_isolated(tmp_path, monkeypatch):
    client, main = make_client(tmp_path, monkeypatch)

    assert client.post(
        "/payments/charge",
        json={"order_id": "unauthorized", "amount": 1, "simulate_failure": False},
    ).status_code == 401
    assert client.get("/health").status_code == 200
    assert client.get("/metrics").status_code == 200
    from prometheus_client import REGISTRY
    assert main.registry is not REGISTRY


def test_metrics_use_bounded_labels(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    client.post(
        "/payments/charge",
        headers={"X-Service-Secret": "test-secret"},
        json={"order_id": "private-order-id", "amount": 1, "simulate_failure": False},
    )

    metrics = client.get("/metrics").text
    assert 'payment_attempts_total{result="charged"}' in metrics
    assert "private-order-id" not in metrics
