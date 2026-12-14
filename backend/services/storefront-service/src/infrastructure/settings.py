from pydantic import Field, PositiveFloat
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    storefront_catalog_grpc_target: str = "catalog-grpc:8081"
    storefront_catalog_token_file: str = "/run/catalog-grpc-read/token"
    storefront_catalog_ca_file: str = ""
    storefront_catalog_timeout_seconds: PositiveFloat = 0.220
    storefront_search_timeout_seconds: PositiveFloat = 0.300

    storefront_profile_grpc_target: str = "identity-profile:8081"
    storefront_profile_ca_file: str = ""
    storefront_profile_timeout_seconds: PositiveFloat = 0.300
    storefront_keycloak_timeout_seconds: PositiveFloat = 3.0
    storefront_keycloak_issuer: str = ""
    storefront_keycloak_jwks_url: str = ""
    storefront_keycloak_secret_file: str = ""

    storefront_order_grpc_target: str = ""
    storefront_order_ca_file: str = ""
    storefront_order_timeout_seconds: PositiveFloat = 0.220
    storefront_order_mutation_timeout_seconds: PositiveFloat = 0.450
    storefront_checkout_timeout_seconds: PositiveFloat = 0.750

    storefront_circuit_breaker_failure_threshold: int = Field(default=5, ge=1, le=100)
    storefront_circuit_breaker_break_seconds: float = Field(default=15, ge=1, le=300)
    storefront_read_retry_budget_ratio: float = Field(default=0.05, ge=0, le=0.5)
    storefront_read_retry_budget_min_requests: int = Field(default=20, ge=1, le=10000)

    storefront_web_public_origin: str = ""
    storefront_web_secret_file: str = ""
    storefront_web_redis_url: str = ""
    storefront_web_cipher_file: str = ""
    storefront_web_previous_cipher_files: str = ""
