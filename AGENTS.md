# Repository Guidelines

## Project Overview

Local learning demo for synchronous saga orchestration, Prometheus metrics, and Grafana dashboards. Three FastAPI business services coordinate a simulated order workflow; no real payments are processed.

## Architecture & Data Flow

`order_service` owns `POST /orders` and orchestrates inventory reservation, payment charge, and compensation. A failed flow releases reserved stock; a post-charge failure also refunds. Inventory and payment are independent services, each with its own SQLite database. Internal requests authenticate with `X-Service-Secret`. Each service exposes `/health` and `/metrics`; Prometheus scrapes all three, and Grafana provisions dashboards from `grafana/dashboards/`.

In Compose, each service listens on container port 8000. Order calls inventory and payment using `INVENTORY_URL` and `PAYMENT_URL`. The order flow uses synchronous HTTPX calls with bounded timeouts; preserve explicit compensation and persistence behavior when changing saga steps.

## Key Directories

- `order_service/`: order API, saga orchestration, order persistence, and compensation.
- `inventory_service/`: stock reservations, releases, and inventory persistence.
- `payment_service/`: simulated charges and refunds.
- `tests/`: service and traffic-generator tests, organized by component.
- `scripts/`: local operational helpers, including traffic generation.
- `prometheus/`, `grafana/`: scrape configuration, provisioning, and dashboard JSON.
- `docs/superpowers/`: design specification and implementation plan; useful context, but implementation is authoritative.

## Development Commands

```sh
cp .env.example .env
uv sync
uv run pytest
uv run ty check
podman compose up --build -d
uv run python scripts/generate_traffic.py
```

Service docs and metrics are on ports 8000 (order), 8001 (inventory), and 8002 (payment); Grafana is on 3000 and Prometheus on 9090. Stop the stack with `podman compose down`; this preserves SQLite volumes. `podman compose down -v` deletes persisted data.

## Code Conventions & Common Patterns

- Use FastAPI route handlers with Pydantic request models; follow each service's existing module-level app and configuration patterns.
- Read service configuration from environment variables. Internal service endpoints require `X-Service-Secret`.
- Use parameterized SQLite SQL and explicit transactions for state-changing inventory operations; each service must keep its database isolated.
- Keep orchestration synchronous and downstream HTTP calls bounded. Preserve compensation ordering and persist the final order outcome.
- Metrics use Prometheus counters, gauges, and histograms. Keep label values bounded; do not use request IDs, order IDs, or other unbounded values as labels.
- Scenario flags (`slow_inventory`, `simulate_payment_failure`, `simulate_finalize_failure`) are demo behavior, not production payment functionality.

## Important Files

- `order_service/main.py`, `inventory_service/main.py`, `payment_service/main.py`: service APIs and business logic.
- `compose.yaml`, `Dockerfile`: local stack topology and container build.
- `pyproject.toml`, `uv.lock`, `.python-version`: dependency, tooling, and Python-version definitions.
- `prometheus/prometheus.yml`: scrape targets and interval.
- `grafana/provisioning/` and `grafana/dashboards/saga-overview.json`: dashboard provisioning and visualization.
- `scripts/generate_traffic.py`: sends compensated failure scenarios for monitoring exercises.

## Runtime/Tooling Preferences

Python 3.13 or newer, managed with `uv`; use `uv run` for project commands. Dependencies and the lockfile are declared in `pyproject.toml` and `uv.lock`. Container workflows use Podman Compose. Do not install or manage dependencies separately from the project configuration.

## Testing & QA

Run `uv run pytest` (or `uv run pytest tests/<component>/`) and `uv run ty check`. Tests use pytest, FastAPI `TestClient`, temporary SQLite databases, monkeypatched environment variables, and HTTPX mock transports for downstream calls. Cover endpoint results, persisted state, authentication, idempotency, compensation, and metric-label behavior when changing those paths. No coverage threshold is configured. The inventory slow-processing test intentionally waits at least two seconds.
