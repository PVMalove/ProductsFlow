from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "dev"
    identity_jwt_private_key_path: str = ""
    identity_access_token_ttl_hours: int = 1
    identity_owner_barrier_key_file: str = ""
    identity_keycloak_admin_client: str = ""
    identity_keycloak_admin_secret_file: str = ""
    identity_profile_grpc_bind: str = "[::]:8081"
    identity_profile_tls_cert_file: str = ""
    identity_profile_tls_key_file: str = ""
    identity_profile_keycloak_issuer: str = ""
    identity_profile_keycloak_jwks_url: str = ""
    identity_profile_keycloak_clients: str = ""
    identity_database_url: str = ""
    identity_amqp_url: str = "amqp://guest:guest@localhost:5672/"
    identity_outbox_poll_interval_seconds: float = 5.0
    admin_email: str = ""
    admin_password: str = ""

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
