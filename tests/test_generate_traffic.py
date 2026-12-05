import pytest

from scripts.generate_traffic import build_payload, validate_response


def test_payload_triggers_refund_and_inventory_release():
    assert build_payload() == {
        "sku": "widget",
        "quantity": 1,
        "simulate_finalize_failure": True,
    }


def test_generator_stops_if_compensation_is_not_confirmed():
    assert validate_response({"order_id": "order-1", "status": "failed"}) == "order-1"
    with pytest.raises(RuntimeError):
        validate_response({"order_id": "order-1", "status": "compensation_failed"})
