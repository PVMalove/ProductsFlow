from pydantic import PositiveFloat
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    storefront_catalog_grpc_target: str = "catalog-grpc:8081"
    storefront_catalog_token_file: str = "/run/catalog-grpc-read/token"
    storefront_catalog_ca_file: str = ""
    storefront_catalog_timeout_seconds: PositiveFloat = 3.0

    storefront_profile_grpc_target: str = "identity-profile:8081"
    storefront_profile_ca_file: str = ""
    storefront_profile_timeout_seconds: PositiveFloat = 3.0
    storefront_keycloak_issuer: str = ""
    storefront_keycloak_jwks_url: str = ""
    storefront_keycloak_secret_file: str = ""

    storefront_order_grpc_target: str = ""
    storefront_order_ca_file: str = ""
    storefront_order_timeout_seconds: PositiveFloat = 5.0

    storefront_web_public_origin: str = ""
    storefront_web_secret_file: str = ""
    storefront_web_redis_url: str = ""
    storefront_web_cipher_file: str = ""
    storefront_web_previous_cipher_files: str = ""
