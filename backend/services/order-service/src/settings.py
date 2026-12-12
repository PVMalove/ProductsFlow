from pydantic import PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "dev"
    saga_masstransit_publish: bool = True
    order_database_url: str = ""
    # Базовый URL identity-service для `IdentityClient` (JWKS-верификация,
    # ADR 0005/0011) — имя сервиса compose-сети (`backend/docker-compose.yml`),
    # не публичный хост.
    order_identity_base_url: str = "http://identity-api:8000"
    # Базовый URL catalog-service для авторитетного checkout quote
    # (issue #372, D9) — имя сервиса compose-сети, не публичный хост.
    order_catalog_base_url: str = "http://catalog-api:8000"
    order_catalog_grpc_target: str = ""
    order_catalog_grpc_root_cert_path: str = ""
    order_catalog_grpc_timeout_seconds: PositiveFloat = 5.0
    order_amqp_url: str = "amqp://guest:guest@localhost:5672/"
    # issue #372, D6/D8: интервал периодического дренажа reservation_outbox
    # в order-outbox-worker — тот же приём, что `catalog_outbox_poll_interval_seconds`.
    order_outbox_poll_interval_seconds: float = 5.0
    order_saga_step_timeout_seconds: PositiveInt = 180
    # issue #375, D7: `payment_method_token` для `payment.authorize.v1` —
    # селектор сценария Test PSP (`success`/`decline`/`timeout`, ADR 0016:17)
    # для demo/test, не секрет. Checkout API не несёт способа оплаты, поэтому
    # сценарий задаётся на deployment, а не на Order (R2 брифа).
    order_payment_method_token: str = "success"
    order_customer_grpc_bind: str = "[::]:8081"
    order_customer_keycloak_issuer: str = ""
    order_customer_keycloak_jwks_url: str = ""
    order_customer_tls_key_file: str = ""
    order_customer_tls_cert_file: str = ""
    order_catalog_exchange_secret_file: str = ""
    order_kafka_bootstrap_servers: str = ""
    order_kafka_ca_file: str = ""
    order_kafka_allow_plaintext: bool = False
    order_kafka_events_topic: str = "productsflow.order.events.v1"
    order_kafka_saga_replies_enabled: bool = False
    order_kafka_saga_replies_topic: str = "productsflow.order.saga.replies.v1"
    order_kafka_saga_replies_group: str = "order-saga-orchestrator"

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
