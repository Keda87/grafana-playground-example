# Saga Monitoring Demo Design

## Goal

Build a small local Podman example for learning synchronous orchestration-based sagas and Prometheus metrics, with a Grafana dashboard that can be extended manually.

## Scope and topology

There are exactly three business services: `order-service`, `inventory-service`, and `payment-service`. `order-service` is the saga orchestrator; inventory and payment do not coordinate with each other. All are Python FastAPI applications communicating over synchronous HTTP on a private Podman network. The deployment also runs Prometheus and Grafana; these are monitoring containers, not business services.

Each application has its own SQLite database, accessed with parameterized raw SQL and persisted in its own named Podman volume mounted at `/data`. No database file or table is shared between services. Schema initialization is local to each service.

## Saga behavior

1. `order-service` creates and persists an order in `pending` state.
2. It asks `inventory-service` to reserve the requested quantity.
3. It asks `payment-service` to simulate payment.
4. On success, it marks the order `completed`.
5. On a failure after inventory reservation, it requests inventory release and marks the order `failed`; compensation outcomes are recorded and exposed as metrics.

The payment service persists simulated payment/refund records. Payment and refund are demonstrations only; no real balance or external payment gateway exists. The implementation must make the refund scenario explicit and deterministic so the refund metric is observable, without adding a fourth business service or a message broker.

Calls between business services use one shared static secret supplied through an environment variable and sent in a request header. No Keycloak or centralized identity service. Secrets must not be committed as literal production credentials; the local compose setup may provide a clearly documented demo-only value or read it from an environment variable.

HTTP calls use bounded timeouts. A downstream error/timeout produces a failed saga and runs applicable compensations. No automatic retries or distributed transaction protocol are in scope.

## Slow-path demonstration

An order request can explicitly request a slow inventory operation. `order-service` forwards this flag to `inventory-service`, which waits a fixed, documented duration before responding. The flag is off by default; no random delays. This lets users compare inventory HTTP latency, inventory saga-step duration, and total saga duration in Grafana.

## Metrics

Each business service exposes an unauthenticated Prometheus `/metrics` endpoint on the private Podman network. Use `prometheus-client` and only Counter, Gauge, and Histogram metrics; do not add Summary metrics.

Metric families:

- Counters: orders by bounded outcome; HTTP requests by service/method/route/status; saga compensation attempts by bounded step/result; payment attempts and refunds by bounded result.
- Gauges: in-progress sagas and active inventory reservations (and stock only if represented with bounded product categories).
- Histograms: HTTP request duration by service/method/route/status; total saga duration by outcome; saga step duration by bounded step.

Labels must have bounded cardinality. Never use order IDs, arbitrary product IDs, or other unbounded request values as labels. Use normalized route templates rather than raw URLs. Metric names, label sets, and histogram buckets are documented in the implementation and kept consistent across services.

## Monitoring and local deployment

A Podman Compose file runs the three business services, Prometheus, and Grafana on one private network. Only the order API and Grafana need host-published ports; internal service and metrics ports remain private unless needed for local diagnosis. Prometheus configuration and Grafana provisioning/dashboard JSON are committed to the repository. Prometheus scrapes all three `/metrics` endpoints. Grafana is provisioned with Prometheus as its data source and an editable starter dashboard for order outcomes, saga/step latency, HTTP errors/latency, reservations, payment outcomes, and compensations. No credentials or dashboard state are required for the demo beyond documented local defaults.

## Tooling and quality

All services use Python and FastAPI, with `uv` for dependency management, virtual environments, and running project commands. `pyproject.toml` and `uv.lock` define the environment. `ty` is the static type checker; it reduces type-related errors but is not treated as a guarantee against runtime errors. FastAPI request validation, explicit HTTP error handling, focused tests, and `uv run ty check` are still required. SQL values are always parameterized; SQL is written directly rather than through an ORM. Dependencies and commands are documented in the project configuration.

## Out of scope

Kubernetes manifests, message brokers, async/event-driven sagas, Keycloak, real payment processing, production secret management, automatic retries, multiple instances, and a production-grade dashboard are excluded. The dashboard is a starter for the user to customize.

## Workstream boundaries

1. Grafana/Prometheus: scrape configuration, provisioning, and starter dashboard; owns monitoring files only.
2. Order service: saga orchestration, order persistence, service authentication client, order metrics, and tests.
3. Payment service: payment/refund simulation, persistence, auth validation, metrics, and tests.
4. Inventory service: reserve/release, explicit slow mode, persistence, auth validation, metrics, and tests.

The top-level Podman Compose file, shared environment/config conventions, Python project/tooling configuration, and end-to-end integration are coordinated centrally after the service interfaces and metric names are fixed. Service implementations must agree on HTTP paths, JSON payloads, status codes, secret header, metric names, and compensation semantics before parallel edits begin.
