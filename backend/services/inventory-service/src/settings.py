from typing import Literal

from kernel_platform.outbox.settings import OutboxRetentionOptions
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from core.domain.events.inventory_event_type import DEFAULT_INVENTORY_EVENTS_TOPIC


class Settings(BaseSettings):
    app_env: str = "dev"
    saga_masstransit_publish: bool = True
    inventory_database_url: str = ""
    inventory_read_database_url: str = ""
    inventory_kafka_bootstrap_servers: str = ""
    inventory_kafka_events_topic: str = DEFAULT_INVENTORY_EVENTS_TOPIC
    inventory_kafka_ca_file: str = ""
    inventory_kafka_read_group: str = "inventory-read-model-projector"
    inventory_mongo_url: str = ""
    inventory_mongo_database: str = "productsflow_inventory_read"
    inventory_mongo_write_concern: Literal["majority", "w1", "acknowledged"] = (
        "majority"
    )
    inventory_mongo_read_preference: Literal[
        "primary", "primaryPreferred", "secondaryPreferred", "secondary"
    ] = "primary"
    inventory_mongo_max_staleness_seconds: int = Field(default=90, ge=90, le=3600)
    inventory_projection_strict_freshness: bool = False
    inventory_projection_freshness_seconds: int = Field(default=10, ge=1)
    inventory_kafka_allow_plaintext: bool = False
    inventory_amqp_url: str = "amqp://guest:guest@localhost:5672/"
    # Базовый URL identity-service для `IdentityClient` (JWKS-верификация,
    # `GET /api/v1/users/me`, ADR 0005/0011) — имя сервиса compose-сети
    # (`backend/docker-compose.yml`), не публичный хост.
    inventory_identity_base_url: str = "http://identity-api:8000"
    inventory_outbox_poll_interval_seconds: float = Field(default=1.0, ge=0.1, le=60.0)
    inventory_outbox_batch_size: int = Field(default=50, ge=1, le=500)
    inventory_outbox_reconnect_delay_seconds: float = Field(
        default=5.0, ge=1.0, le=120.0
    )
    inventory_outbox_retention: OutboxRetentionOptions = Field(
        default_factory=OutboxRetentionOptions
    )
    # Issue #370, D6: TTL резерва и интервал polling-loop'а sweep'а — не
    # хардкод, тот же приём, что `inventory_outbox_poll_interval_seconds`.
    inventory_reservation_ttl_minutes: int = 15
    inventory_reservation_sweep_enabled: bool = True
    inventory_reservation_sweep_interval_seconds: float = Field(
        default=30.0, gt=0, le=3600
    )
    inventory_saga_metrics_port: int = Field(default=9101, ge=0, le=65535)
    inventory_reservation_sweep_batch_limit: int = Field(default=50, ge=1, le=500)

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800

    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", env_nested_delimiter="__"
    )


settings = Settings()
