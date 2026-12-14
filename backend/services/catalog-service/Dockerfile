FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS builder
WORKDIR /srv

COPY pyproject.toml uv.lock ./
COPY libs/kernel-domain/pyproject.toml libs/kernel-domain/
COPY libs/kernel-platform/pyproject.toml libs/kernel-platform/
COPY libs/observability/pyproject.toml libs/observability/
COPY libs/test-support/pyproject.toml libs/test-support/
COPY libs/persistence-sqlserver/pyproject.toml libs/persistence-sqlserver/
COPY libs/contracts-grpc/pyproject.toml libs/contracts-grpc/
COPY libs/order-contracts/pyproject.toml libs/order-contracts/
COPY libs/security-identity/pyproject.toml libs/security-identity/
COPY libs/messaging-kafka/pyproject.toml libs/messaging-kafka/
COPY libs/messaging-rabbitmq/pyproject.toml libs/messaging-rabbitmq/
COPY libs/persistence-postgres/pyproject.toml libs/persistence-postgres/
COPY libs/observability-core/pyproject.toml libs/observability-core/
COPY services/identity-service/pyproject.toml services/identity-service/
COPY services/catalog-service/pyproject.toml services/catalog-service/
COPY services/support-service/pyproject.toml services/support-service/
COPY services/inventory-service/pyproject.toml services/inventory-service/
COPY services/payment-service/pyproject.toml services/payment-service/
COPY services/order-service/pyproject.toml services/order-service/

RUN uv sync --package catalog-service  --no-dev --no-install-project

COPY libs/kernel-domain/src libs/kernel-domain/src
COPY libs/kernel-platform/src libs/kernel-platform/src
COPY libs/observability/src libs/observability/src
COPY libs/contracts-grpc/src libs/contracts-grpc/src
COPY libs/order-contracts/src libs/order-contracts/src
COPY libs/security-identity/src libs/security-identity/src
COPY libs/messaging-kafka/src libs/messaging-kafka/src
COPY libs/messaging-rabbitmq/src libs/messaging-rabbitmq/src
COPY libs/persistence-postgres/src libs/persistence-postgres/src
COPY libs/persistence-sqlserver/src libs/persistence-sqlserver/src
COPY libs/observability-core/src libs/observability-core/src
COPY services/catalog-service/src services/catalog-service/src
COPY services/catalog-service/assets services/catalog-service/assets
RUN uv sync --package catalog-service  --no-dev

FROM builder AS sqlserver_builder
RUN uv sync --package catalog-service --no-dev --extra sqlserver

FROM python:3.14-slim AS runtime
WORKDIR /srv

COPY --from=builder /srv/.venv /srv/.venv
COPY --from=builder /srv/services/catalog-service/src/infrastructure/db /srv/infrastructure/db
# catalog-bootstrap (issue #208) reads this relative to WORKDIR, same as the
# `infrastructure/db` copy above.
COPY --from=builder /srv/services/catalog-service/assets /srv/assets
COPY --from=builder /srv/libs /srv/libs
COPY --from=builder /srv/services/catalog-service/src /srv/services/catalog-service/src
ENV PATH="/srv/.venv/bin:$PATH"
ENV PYTHONPATH="/srv/services/catalog-service/src"

FROM runtime AS migrator
CMD ["python", "-m", "hosts.migrator", "--migrate-only"]

FROM runtime AS owner_worker
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.owner_worker"]

FROM runtime AS outbox_worker
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.outbox_worker"]

FROM runtime AS sqlserver_runtime
COPY --from=sqlserver_builder /srv/.venv /srv/.venv
RUN set -eu; \
    . /etc/os-release; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl libgssapi-krb5-2; \
    curl -fsSL "https://packages.microsoft.com/config/debian/${VERSION_ID}/packages-microsoft-prod.deb" -o /tmp/microsoft-prod.deb; \
    dpkg -i /tmp/microsoft-prod.deb; \
    apt-get update; \
    ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18; \
    rm -rf /var/lib/apt/lists/* /tmp/microsoft-prod.deb
FROM sqlserver_runtime AS sqlserver_migrator
CMD ["python", "-m", "hosts.sqlserver_migrator"]

FROM sqlserver_runtime AS sqlserver_outbox_worker
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.sqlserver_outbox_worker"]

FROM sqlserver_runtime AS sqlserver_grpc_api
STOPSIGNAL SIGINT
EXPOSE 8081
CMD ["python", "-m", "hosts.grpc_api"]

FROM sqlserver_runtime AS sqlserver_http_api
EXPOSE 8000
CMD ["uvicorn", "hosts.http_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM sqlserver_runtime AS sqlserver_owner_worker
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.owner_worker"]

FROM sqlserver_runtime AS sqlserver_search_worker
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.search_worker"]

FROM sqlserver_runtime AS sqlserver_search_reconciler
CMD ["sh", "-c", "while true; do python -m hosts.search_reindex --reconcile-only; sleep 86400; done"]

FROM runtime AS search_worker
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.search_worker"]

FROM runtime AS sales_worker
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.read_model_worker"]

FROM runtime AS card_migrator
CMD ["python", "-m", "hosts.card_projector_migrator"]

FROM runtime AS card_projector
STOPSIGNAL SIGINT
CMD ["python", "-m", "hosts.card_projector_worker"]

FROM runtime AS search_reconciler
CMD ["sh", "-c", "while true; do python -m hosts.search_reindex --reconcile-only; sleep 86400; done"]

FROM runtime AS grpc_api
STOPSIGNAL SIGINT
EXPOSE 8081
CMD ["python", "-m", "hosts.grpc_api"]

FROM runtime AS http_api
EXPOSE 8000
CMD ["uvicorn", "hosts.http_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
