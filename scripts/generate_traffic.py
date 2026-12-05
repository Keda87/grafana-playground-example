import json
import time
from urllib.request import Request, urlopen

ORDER_URL = "http://127.0.0.1:8000/orders"
INTERVAL_SECONDS = 1.0


def build_payload() -> dict[str, str | int | bool]:
    return {
        "sku": "widget",
        "quantity": 1,
        "simulate_finalize_failure": True,
    }


def validate_response(result: object) -> str:
    if not isinstance(result, dict):
        raise RuntimeError("Order response was not a JSON object")
    order_id = result.get("order_id")
    status = result.get("status")
    if status != "failed" or not isinstance(order_id, str):
        raise RuntimeError(f"Refund/release was not confirmed: {result}")
    return order_id


def send_order() -> str:
    request = Request(
        ORDER_URL,
        data=json.dumps(build_payload()).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        return validate_response(json.loads(response.read()))


def main() -> None:
    count = 0
    print("Sending refund-and-release orders once per second; Ctrl+C to stop.", flush=True)
    try:
        while True:
            order_id = send_order()
            count += 1
            if count % 10 == 0:
                print(f"transactions={count} last_order={order_id} status=refunded_and_released", flush=True)
            time.sleep(INTERVAL_SECONDS)
    except KeyboardInterrupt:
        print(f"Stopped after {count} transactions.", flush=True)


if __name__ == "__main__":
    main()
