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
COPY services/storefront-service/pyproject.toml services/storefront-service/
RUN uv sync --package storefront-service --no-dev --no-install-workspace

COPY libs/kernel-domain/src libs/kernel-domain/src
COPY libs/kernel-platform/src libs/kernel-platform/src
COPY libs/observability/src libs/observability/src
COPY libs/contracts-grpc/src libs/contracts-grpc/src
COPY libs/order-contracts/src libs/order-contracts/src
COPY libs/security-identity/src libs/security-identity/src
COPY libs/messaging-kafka/src libs/messaging-kafka/src
COPY libs/messaging-rabbitmq/src libs/messaging-rabbitmq/src
COPY libs/persistence-postgres/src libs/persistence-postgres/src
COPY libs/observability-core/src libs/observability-core/src
RUN uv sync --package storefront-service --no-dev --no-editable

FROM python:3.14-slim
WORKDIR /srv
COPY --from=builder /srv/.venv /srv/.venv
COPY services/storefront-service/src /srv/storefront
ENV PATH="/srv/.venv/bin:$PATH" PYTHONPATH="/srv/storefront"
EXPOSE 8000
CMD ["uvicorn", "hosts.http_api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
