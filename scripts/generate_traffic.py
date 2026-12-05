import json
import random
import time
from urllib.request import Request, urlopen

ORDER_URL = "http://127.0.0.1:8000/orders"
INTERVAL_SECONDS = 1.0
SKUS = ("widget", *(f"sku-{number:02d}" for number in range(1, 51)))


def build_payload(
    sku: str | None = None, *, insufficient: bool = False, successful: bool = False
) -> dict[str, str | int | bool]:
    payload: dict[str, str | int | bool] = {
        "sku": sku if sku is not None else random.choice(SKUS),
        "quantity": 10001 if insufficient else 1,
    }
    if not successful and not insufficient:
        payload["simulate_finalize_failure"] = True
    return payload


def validate_response(result: object, *, expected_status: str = "failed") -> str:
    if not isinstance(result, dict):
        raise RuntimeError("Order response was not a JSON object")
    order_id = result.get("order_id")
    status = result.get("status")
    if status != expected_status or not isinstance(order_id, str):
        raise RuntimeError(f"Expected status {expected_status!r}, got: {result}")
    return order_id


def send_order(*, insufficient: bool = False, successful: bool = False) -> str:
    request = Request(
        ORDER_URL,
        data=json.dumps(build_payload(insufficient=insufficient, successful=successful)).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    expected_status = "failed" if insufficient or not successful else "completed"
    with urlopen(request, timeout=10) as response:
        return validate_response(json.loads(response.read()), expected_status=expected_status)


def main() -> None:
    count = 0
    print("Sending random-SKU orders: every 10th exceeds stock, every 5th other order succeeds; Ctrl+C to stop.", flush=True)
    try:
        while True:
            count += 1
            insufficient = count % 10 == 0
            successful = count % 5 == 0 and not insufficient
            order_id = send_order(insufficient=insufficient, successful=successful)
            if count % 10 == 0:
                scenario = "insufficient_stock"
            elif successful:
                scenario = "completed"
            else:
                scenario = "refunded_and_released"
            if count % 5 == 0:
                print(f"transactions={count} last_order={order_id} status={scenario}", flush=True)
            time.sleep(INTERVAL_SECONDS)
    except KeyboardInterrupt:
        print(f"Stopped after {count} transactions.", flush=True)


if __name__ == "__main__":
    main()
