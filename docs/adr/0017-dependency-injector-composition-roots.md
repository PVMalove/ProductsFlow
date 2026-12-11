# 0017. Dependency Injector composition roots and request-scoped database sessions

**Status** Accepted.

Catalog, Identity, Support, Order, Inventory, and Payment each own a declarative Dependency Injector container in
`core/container.py`. Service settings enter through a `Configuration` provider.
The container assembles adapters, repositories, units of work, and CQRS handlers.
The shared platform libraries provide infrastructure primitives and remain independent
of the service containers.

## HTTP lifecycle

Each FastAPI app factory accepts a container and wires a fresh set of route and
authentication callables. The ASGI entrypoint exports an app built with the production
configuration. Tests construct their own apps and override providers on those containers.

Business HTTP requests use one SQLAlchemy `AsyncSession` supplied by
`ContextLocalResource`. The ASGI request adapter enters it using `Closing` and releases
it when the response completes or the app raises. Handlers receive their dependencies
via `@inject` and `Depends(Provide[Container.*])`. FastAPI handles HTTP authentication
and error mapping. Metrics and generated API documentation bypass the session scope.
Unit-of-work commit and rollback semantics follow [ADR 0006](0006-service-internal-architecture-baseline.md).

Support reads ticket lists and their messages through the read-only engine when a
distinct replica is configured. Its authorization checks and writes bind to the primary.
Both bindings use the same session within a request. The Support board WebSocket opens
a short primary session for each access check.

## Process lifecycle

Each entrypoint selects and closes its own process resources. Background handlers and
CLI jobs open a bounded database session for a message, a batch, or a job.

| Service | HTTP process | Background processes and jobs |
|---|---|---|
| Catalog | PostgreSQL, identity client preload, configured search and cache, on-demand image storage | RabbitMQ for event workers, PostgreSQL and OpenSearch for reindex, bucket creation and demo data in bootstrap |
| Identity | PostgreSQL and local JWT verification | RabbitMQ for outbox, dedicated HTTP clients for the Keycloak worker and gRPC profile, PostgreSQL for bootstrap and account binding |
| Support | PostgreSQL, optional read replica, Redis board listener, configured audio storage and webhook credentials | RabbitMQ for ticket and projection worker, HTTP clients for voice transcription and Telegram, PostgreSQL for bootstrap |
| Order | PostgreSQL, Identity preload, Catalog HTTP or gRPC | RabbitMQ for saga and outbox, PostgreSQL notifications for the outbox relay, dedicated Keycloak and Catalog gRPC clients for the customer RPC host, PostgreSQL for bootstrap |
| Inventory | PostgreSQL, optional stock-read replica, and Identity preload | RabbitMQ for saga and outbox, PostgreSQL notifications for outbox, PostgreSQL for bootstrap |
| Payment | PostgreSQL, Identity preload, and PSP startup validation | RabbitMQ for saga and outbox, PostgreSQL notifications for outbox, PSP for saga commands, PostgreSQL for bootstrap |

The processes keep their existing readiness checks. Application state is supplied through
providers. Framework instrumentation may keep its registration flags in framework state.
