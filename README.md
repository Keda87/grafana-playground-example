# Saga Monitoring Demo

A local learning project for synchronous saga orchestration, custom Prometheus metrics, and Grafana dashboards. The three business services are order, inventory, and payment. Each has a separate SQLite database; Prometheus and Grafana are supporting containers.

## Saga flow

GitHub renders Mermaid diagrams directly in Markdown.

```mermaid
sequenceDiagram
    actor Client
    participant Order as Order Service
    participant Inventory as Inventory Service
    participant Payment as Payment Service

    Client->>Order: POST /orders
    Order->>Order: Persist pending order
    Order->>Inventory: Reserve SKU and quantity
    alt Insufficient stock
        Inventory-->>Order: Reject reservation
        Order->>Order: Persist failed order
        Order-->>Client: failed
    else Reservation succeeds
        Inventory-->>Order: Reserved
        Order->>Payment: Charge payment
        alt Charge succeeds and order finalizes
            Payment-->>Order: Charged
            Order->>Order: Persist completed order
            Order-->>Client: completed
        else Charge fails
            Payment-->>Order: Failed
            Order->>Inventory: Release reservation
            Inventory-->>Order: Released
            Order->>Order: Persist failed order
            Order-->>Client: failed
        else Finalization fails after charge
            Payment-->>Order: Charged
            Order->>Payment: Refund payment
            Payment-->>Order: Refunded
            Order->>Inventory: Release reservation
            Inventory-->>Order: Released
            Order->>Order: Persist failed order
            Order-->>Client: failed
        end
    end
```

## Run locally

```sh
cp .env.example .env
uv sync
uv run pytest
uv run ty check
podman compose up --build -d
```

- Order API, docs, metrics: <http://localhost:8000/docs> · <http://localhost:8000/metrics>
- Inventory docs, metrics: <http://localhost:8001/docs> · <http://localhost:8001/metrics>
- Payment docs, metrics: <http://localhost:8002/docs> · <http://localhost:8002/metrics>
- Grafana: <http://localhost:3000> (default login: `admin` / `admin`)
- Prometheus: <http://localhost:9090>

The local `SERVICE_SECRET` is a demo-only static value. Override it in `.env`; never reuse it outside this local example.

Order requests support deterministic scenarios:

```sh
curl -X POST http://localhost:8000/orders \
  -H 'Content-Type: application/json' \
  -d '{"sku":"widget","quantity":1}'

curl -X POST http://localhost:8000/orders \
  -H 'Content-Type: application/json' \
  -d '{"sku":"widget","quantity":1,"slow_inventory":true}'
```

`slow_inventory` delays inventory by two seconds. `simulate_payment_failure` demonstrates releasing inventory after a failed charge. `simulate_finalize_failure` demonstrates refunding a successful simulated charge and releasing inventory. These flags are for learning only; no real payments are made.

To generate random-SKU traffic with a mix of successful, insufficient-stock, and compensated orders, run:

```sh
uv run python scripts/generate_traffic.py
```

It sends one order per second: every fifth order (except every tenth) succeeds and consumes one unit; every tenth requests more than the initial stock and fails; the rest refund and release inventory. Press `Ctrl+C` to stop it.

SQLite data persists in separate named Podman volumes: `order-data`, `inventory-data`, and `payment-data`. `podman compose down` preserves them; `podman compose down -v` deletes them.
