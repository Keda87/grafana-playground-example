# Saga Monitoring Demo Implementation Plan

> **For agentic workers:** Execute the four component tasks in separate Herdr panes as requested. Do not edit files outside the task's ownership. The coordinator owns shared project configuration, Podman Compose, integration, and final verification.

**Goal:** Build a local Podman demo with three FastAPI saga services, independent SQLite databases, Prometheus metrics, and a provisioned Grafana dashboard.

**Architecture:** `order-service` synchronously orchestrates inventory reservation and simulated payment, compensating by releasing inventory and refunding a successful payment when a deterministic post-payment failure is requested. Each business service owns a SQLite file in its own named volume. Prometheus scrapes all three services; Grafana is provisioned from checked-in files.

**Tech Stack:** Python 3.13, FastAPI, uv, SQLite (`sqlite3` parameterized raw SQL), HTTPX, `prometheus-client`, `ty`, pytest, Podman Compose, Prometheus, Grafana.

**Spec:** `docs/superpowers/specs/2026-12-05-saga-monitoring-demo-design.md`

## Global Constraints

- Exactly three business services: `order-service`, `inventory-service`, and `payment-service`; Prometheus and Grafana are supporting containers.
- Service-to-service communication is synchronous HTTP over the private Podman network and uses a shared environment-supplied `X-Service-Secret`.
- Each service has its own SQLite database mounted under `/data`; use parameterized raw SQL, no ORM.
- Use `uv` and commit `pyproject.toml` plus `uv.lock`; run type checks with `uv run ty check`.
- Expose `/metrics` per service with Counter, Gauge, and Histogram only; never use IDs or arbitrary input as metric labels.
- Slow inventory behavior is opt-in and fixed-duration; no random delay.
- Service implementations use bounded HTTP timeouts, validate request payloads, and expose normalized route labels.

## Shared contracts

- Root Python packages: `order_service`, `inventory_service`, `payment_service`; app objects: `order_service.main:app`, `inventory_service.main:app`, `payment_service.main:app`.
- `POST /orders` accepts `{"sku":"widget","quantity":1,"slow_inventory":false,"simulate_payment_failure":false,"simulate_finalize_failure":false}`. `quantity` must be positive. `sku` is the single seeded demo SKU `widget`.
- `order-service` calls `POST /reservations` with `{"order_id":string,"sku":"widget","quantity":int,"slow":bool}`; inventory returns `{"status":"reserved"}` or a 4xx for insufficient stock. `DELETE /reservations/{order_id}` releases an active reservation idempotently and returns `{"status":"released"}` or `{"status":"already_released"}`.
- `order-service` calls `POST /payments/charge` with `{"order_id":string,"amount":number,"simulate_failure":bool}`. Payment returns `{"status":"charged"}` or `{"status":"failed"}`. A failed simulated payment is not charged and does not need a refund.
- `order-service` calls `POST /payments/{order_id}/refund` after a successful charge when `simulate_finalize_failure=true`; payment returns `{"status":"refunded"}`. The order is then failed and inventory reservation is released. This is the deterministic refund demonstration; there is no real money movement.
- All internal endpoints require `X-Service-Secret` matching `SERVICE_SECRET`; `/metrics` and the external `POST /orders` endpoint do not.
- Inventory starts with 10 units of `widget`. A slow reservation sleeps exactly 2 seconds before responding.
- Service URL environment variables: `INVENTORY_URL`, `PAYMENT_URL`; database variables: `ORDER_DB_PATH`, `INVENTORY_DB_PATH`, `PAYMENT_DB_PATH`; all default to `/data/<service>.db` in containers. `SERVICE_SECRET` is required by all services and is supplied by compose from the environment with a documented local demo default.
- Prometheus target jobs: `order-service:8000`, `inventory-service:8000`, `payment-service:8000`.

## File ownership

- Coordinator: `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, root `Dockerfile`, `compose.yaml`, `.env.example`, README, shared test configuration, and all integration/e2e tests.
- Grafana worker: `prometheus/prometheus.yml`, `grafana/provisioning/datasources/prometheus.yml`, `grafana/provisioning/dashboards/provider.yml`, `grafana/dashboards/saga-overview.json`.
- Order worker: `order_service/**`, `tests/order_service/**`.
- Payment worker: `payment_service/**`, `tests/payment_service/**`.
- Inventory worker: `inventory_service/**`, `tests/inventory_service/**`.

## Task 1: Shared project scaffold (coordinator)

**Files:** create the coordinator-owned root files above. Do not create the service modules, monitoring files, or service tests.

- [ ] Create a single uv project with runtime dependencies `fastapi`, `uvicorn[standard]`, `httpx`, and `prometheus-client`; development dependencies `pytest` and `ty`; Python version `>=3.13`.
- [ ] Add pytest config for repository-root imports and a `check` script that runs `uv run ty check`.
- [ ] Generate `uv.lock` with `uv lock`; commit the lockfile to the repo.
- [ ] Create root `Dockerfile` based on `python:3.13-slim`, install uv, copy the lock/project and source, run `uv sync --frozen`, and use `/app` as workdir.
- [ ] Add `.env.example` with `SERVICE_SECRET=local-demo-secret-change-me`; Compose may use `${SERVICE_SECRET:-local-demo-secret-change-me}` so the demo starts without setup.
- [ ] Add README commands: `uv sync`, `uv run pytest`, `uv run ty check`, `podman compose up --build`, and URLs `http://localhost:8000/docs`, `http://localhost:3000`.
- [ ] Confirm the root scaffold is ready before starting service workers; send each worker its exact owned paths and the shared contracts above.

## Task 2: Inventory service (Herdr pane 1)

**Files:** `inventory_service/main.py`, `tests/inventory_service/test_main.py`.

**Interfaces:** Implements the shared inventory HTTP contract; owns inventory SQLite initialization and metrics registry. Depends only on root project dependencies.

- [ ] Write tests with FastAPI `TestClient` and a temporary SQLite path for startup seeding, successful reservation, insufficient-stock rejection, idempotent release, wrong-secret rejection, slow opt-in, and `/metrics` output.
- [ ] Run `uv run pytest tests/inventory_service/test_main.py -q` and confirm the tests fail before implementation.
- [ ] Implement parameterized SQLite statements and startup seed of one `widget` row with 10 units; reservation and release update stock transactionally.
- [ ] Implement internal auth using constant-time `secrets.compare_digest`; keep `/metrics` outside the internal auth dependency.
- [ ] Implement `slow` as a fixed `time.sleep(2)` before reservation processing; default is false.
- [ ] Export `inventory_reservations_total{result}`, `inventory_reservations_active`, `inventory_stock_units`, `http_server_requests_total{method,route,status}`, and `http_server_request_duration_seconds{method,route,status}` via a service-owned `CollectorRegistry`.
- [ ] Run `uv run pytest tests/inventory_service/test_main.py -q` and `uv run ty check inventory_service`.

## Task 3: Payment service (Herdr pane 2)

**Files:** `payment_service/main.py`, `tests/payment_service/test_main.py`.

**Interfaces:** Implements the shared charge/refund HTTP contract; owns payment/refund SQLite records and metrics registry. Depends only on root project dependencies.

- [ ] Write tests with `TestClient` and temporary SQLite for successful charge, deterministic failed charge with no charged record, refund after successful charge, idempotent refund, wrong-secret rejection, and `/metrics` output.
- [ ] Run `uv run pytest tests/payment_service/test_main.py -q` and confirm the tests fail before implementation.
- [ ] Implement parameterized SQLite schema for one payment per order and refund state; persist each outcome.
- [ ] Implement `POST /payments/charge` and `POST /payments/{order_id}/refund`; reject refund for missing or uncharged payment and return the shared JSON shapes on success.
- [ ] Implement constant-time secret validation for both endpoints; leave `/metrics` unauthenticated.
- [ ] Export `payment_attempts_total{result}`, `payment_refunds_total{result}`, `http_server_requests_total{method,route,status}`, and `http_server_request_duration_seconds{method,route,status}` in an independent `CollectorRegistry`.
- [ ] Run `uv run pytest tests/payment_service/test_main.py -q` and `uv run ty check payment_service`.

## Task 4: Order service (Herdr pane 3)

**Files:** `order_service/main.py`, `tests/order_service/test_main.py`.

**Interfaces:** Implements external `POST /orders` and calls the shared inventory/payment HTTP contracts. Owns order SQLite schema and saga metrics. Depends on the other services only through configured HTTP URLs.

- [ ] Write `TestClient` tests using temporary SQLite and stub HTTPX transports for completed saga, insufficient stock, failed payment with inventory release, slow flag forwarding, post-payment failure with refund plus inventory release, downstream timeout/error, wrong external payload, and `/metrics` output.
- [ ] Run `uv run pytest tests/order_service/test_main.py -q` and confirm the tests fail before implementation.
- [ ] Implement order persistence and a synchronous saga handler using `httpx.Client(timeout=3.0)`; mark `pending` before downstream calls and persist final outcome after required compensation.
- [ ] Track saga duration and bounded steps; on downstream exceptions/timeouts, release inventory when reserved. For `simulate_finalize_failure`, refund the charged payment, release inventory, and mark the order failed.
- [ ] If compensation itself fails, persist a distinct `compensation_failed` outcome instead of claiming rollback succeeded.
- [ ] Validate `SERVICE_SECRET` and the two downstream URL environment variables at startup; send the secret header only to internal service endpoints.
- [ ] Export `orders_total{result}`, `sagas_in_progress`, `saga_duration_seconds{result}`, `saga_step_duration_seconds{step}`, `saga_compensations_total{step,result}`, plus the HTTP server metrics in an independent `CollectorRegistry`.
- [ ] Run `uv run pytest tests/order_service/test_main.py -q` and `uv run ty check order_service`.

## Task 5: Prometheus and Grafana (Herdr pane 4)

**Files:** the Grafana worker-owned paths above.

**Interfaces:** Scrapes the three `/metrics` endpoints and provisions Grafana with the Prometheus datasource and an editable dashboard.

- [ ] Add scrape jobs for `order-service:8000`, `inventory-service:8000`, and `payment-service:8000`, using a 5-second scrape interval.
- [ ] Provision the Prometheus datasource as the default and the dashboard provider with editable dashboards loaded from `/var/lib/grafana/dashboards`.
- [ ] Create a dashboard with panels for order/saga results, saga duration p50/p95, HTTP request rate and errors, HTTP duration p95, reservations/stock, payment outcomes, and compensation/refund counts. Use PromQL against the exact metric names in Tasks 2–4.
- [ ] Keep dashboard panels editable and dashboard JSON checked into the repository; do not hard-code service IDs in labels.
- [ ] Validate YAML with Python/PyYAML only if PyYAML is available in the root project; otherwise validate via Prometheus/Grafana containers during integration.

## Task 6: Podman integration (coordinator)

**Files:** `compose.yaml`, root `README.md`, and integration tests owned by coordinator.

- [ ] Define exactly five containers: three business services, Prometheus, and Grafana; attach all to one private network.
- [ ] Build the same root image for all three services and override commands to run each app on `0.0.0.0:8000`; set DB paths and downstream service URLs explicitly.
- [ ] Mount independent named volumes `order-data:/data`, `inventory-data:/data`, and `payment-data:/data`.
- [ ] Publish only order API port 8000, Grafana port 3000, and Prometheus port 9090 for local learning; never publish inventory/payment API ports.
- [ ] Mount Prometheus and Grafana provisioning/dashboard files read-only; configure Prometheus to scrape internal service DNS names.
- [ ] Add integration tests using TestClient/stub services for completed order and both compensation paths; keep these separate from service unit tests.
- [ ] Run `podman compose config` and correct any errors before container smoke tests.

## Task 7: Verification and user handoff (coordinator)

- [ ] Run `uv run pytest -q` and `uv run ty check` after all agents finish and integration edits are complete.
- [ ] Run `podman compose config`.
- [ ] Run `podman compose up --build -d`, verify all five containers are healthy/available, `curl http://localhost:8000/health`, `curl http://localhost:8000/metrics`, `curl http://localhost:9090/-/ready`, and `curl http://localhost:3000/api/health`.
- [ ] Submit one normal order, one simulated payment failure, one post-payment failure/refund, and one `slow_inventory=true` order; confirm persisted state and non-empty metric series.
- [ ] Stop containers with `podman compose down` without removing named volumes; summarize delivered files, commands, test results, dashboard URL, and any verification that could not run.
