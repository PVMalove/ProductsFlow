from pathlib import Path

from kernel_platform.outbox.settings import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_PUBLISH_TIMEOUT_SECONDS,
    OutboxRetentionOptions,
)
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from infrastructure.read_model.cache_options import CardCacheOptions
from infrastructure.read_model.routing_options import CardSharding

# Дефолт резолвится относительно расположения этого файла на диске
# (стабильно независимо от CWD процесса — `make test`/`make dev` запускают
# pytest/uvicorn из `backend/`, не из директории самого этого пакета).
# Переопределяется абсолютным путём в образе контейнера, где этот модуль
# установлен в `.venv/site-packages` (Dockerfile копирует assets/ в
# /srv/assets).
_DEFAULT_SEED_PLACEHOLDER_IMAGE_PATH = str(
    Path(__file__).resolve().parents[2] / "assets" / "placeholder.jpg"
)


class Settings(BaseSettings):
    app_env: str = "dev"
    catalog_database_url: str = ""
    catalog_sqlserver_database_url: SecretStr = SecretStr("")
    catalog_read_model_cache: CardCacheOptions | None = None
    catalog_read_model_database_url: str = ""
    catalog_read_model_replica_url: SecretStr = SecretStr("")
    catalog_read_model_sharding: CardSharding | None = None
    catalog_read_model_pool_size: int = Field(default=30, ge=1, le=500)
    catalog_read_model_command_timeout_seconds: int = Field(default=15, ge=1, le=120)
    catalog_read_model_max_replica_lag_seconds: float = Field(
        default=5.0, ge=0.1, le=300
    )
    catalog_read_model_replica_probe_interval_seconds: int = Field(
        default=5, ge=1, le=300
    )
    catalog_read_model_max_primary_fallback_concurrency: int = Field(
        default=32, ge=1, le=512
    )
    catalog_read_model_primary_fallback_wait_timeout_ms: int = Field(
        default=250, ge=10, le=10_000
    )
    catalog_tenant_required: bool = False
    catalog_grpc_read_token_file: str = ""
    catalog_checkout_keycloak_issuer: str = ""
    catalog_checkout_keycloak_jwks_url: str = ""
    catalog_owner_barrier_key_file: str = ""
    catalog_kafka_bootstrap_servers: str = ""
    catalog_kafka_ca_file: str = ""
    catalog_kafka_allow_plaintext: bool = False
    catalog_kafka_order_events_topic: str = "productsflow.order.events.v1"
    catalog_kafka_sales_group: str = "productsflow.catalog.sales.v1"
    catalog_grpc_bind: str = "[::]:8081"
    catalog_grpc_tls_cert_path: str = ""
    catalog_grpc_tls_key_path: str = ""
    catalog_amqp_url: str = "amqp://guest:guest@localhost:5672/"
    catalog_opensearch_url: str = "http://localhost:9200"
    catalog_search_index_name: str = "catalog-products"
    catalog_outbox_poll_interval_seconds: float = Field(default=5.0, gt=0)
    catalog_outbox_parallel_publishers: int = Field(default=2, ge=1, le=16)
    catalog_outbox_batch_size: int = Field(default=DEFAULT_BATCH_SIZE, ge=1, le=1000)
    catalog_outbox_publish_timeout_seconds: float = Field(
        default=DEFAULT_PUBLISH_TIMEOUT_SECONDS, gt=0
    )
    catalog_outbox_retention: OutboxRetentionOptions = Field(
        default_factory=OutboxRetentionOptions
    )
    catalog_redis_url: str = "redis://localhost:6379/0"
    # Ровно 60с (issue #293 acceptance criterion 2) — TTL, не сложная
    # адресная инвалидация, и есть контракт свежести первой страницы поиска.
    catalog_search_cache_ttl_seconds: int = 60
    catalog_search_worker_metrics_port: int = 9100
    catalog_rabbitmq_management_url: str = "http://localhost:15672"
    catalog_rabbitmq_management_user: str = "guest"
    catalog_rabbitmq_management_password: str = "guest"
    catalog_search_dlq_poll_interval_seconds: float = 5.0
    catalog_search_reindex_batch_size: int = 500
    catalog_search_reconcile_throttle_seconds: float = 0.05
    # Базовый URL identity-service для `IdentityClient` (JWKS-верификация,
    # `GET /api/v1/users/me`, ADR 0005/0011) — имя сервиса compose-сети
    # (`backend/docker-compose.yml`), не публичный хост.
    catalog_identity_base_url: str = "http://identity-api:8000"
    minio_endpoint: str = "http://minio:9000"
    minio_public_endpoint: str = "http://gateway"
    minio_root_user: str = "minio-admin"
    minio_root_password: str = "minio-secret-key"
    minio_bucket_name_product: str = "product-chunks"
    catalog_seed_placeholder_image_path: str = _DEFAULT_SEED_PLACEHOLDER_IMAGE_PATH

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800

    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )


settings = Settings()
