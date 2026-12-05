import pytest

from scripts.generate_traffic import build_payload, validate_response


def test_payload_supports_compensated_successful_and_insufficient_scenarios(monkeypatch):
    from scripts import generate_traffic

    monkeypatch.setattr(generate_traffic.random, "choice", lambda choices: "sku-37")
    assert build_payload() == {
        "sku": "sku-37",
        "quantity": 1,
        "simulate_finalize_failure": True,
    }
    assert build_payload(successful=True) == {"sku": "sku-37", "quantity": 1}
    assert build_payload(insufficient=True) == {"sku": "sku-37", "quantity": 10001}
    assert len(generate_traffic.SKUS) == 51


def test_generator_stops_if_compensation_is_not_confirmed():
    assert validate_response({"order_id": "order-1", "status": "failed"}) == "order-1"
    with pytest.raises(RuntimeError):
        validate_response({"order_id": "order-1", "status": "compensation_failed"})
