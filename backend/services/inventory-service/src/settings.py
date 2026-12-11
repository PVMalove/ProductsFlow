from kernel_platform.outbox.settings import OutboxRetentionOptions
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "dev"
    saga_masstransit_publish: bool = True
    inventory_database_url: str = ""
    inventory_read_database_url: str = ""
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
    inventory_reservation_sweep_interval_seconds: float = 30.0

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800

    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", env_nested_delimiter="__"
    )


settings = Settings()
