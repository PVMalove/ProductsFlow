from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "dev"
    support_database_url: str = ""
    support_redis_url: str = ""
    support_public_origin: str = ""
    support_intakes_enabled: bool = False
    support_intake_stream: str = "productsflow:support:voice"
    support_audio_s3_endpoint: str = ""
    support_audio_s3_bucket: str = "support-voice"
    support_audio_s3_access_file: str = ""
    support_audio_s3_secret_file: str = ""
    support_whisper_url: str = ""
    support_telegram_webhook_secret_file: str = ""
    support_telegram_bot_token_file: str = ""
    support_board_channel: str = "productsflow:support:board"
    support_read_database_url: str = ""
    support_amqp_url: str = "amqp://guest:guest@localhost:5672/"
    support_outbox_enabled: bool = False
    support_outbox_poll_interval_seconds: float = Field(default=1.0, gt=0)
    support_jwt_public_key_path: str = ""
    support_jwt_public_key: str = ""
    support_jwt_issuer: str = "identity-service"

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
