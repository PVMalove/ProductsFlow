from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class CardShardEndpoint(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    primary_url: SecretStr
    replica_url: SecretStr | None = None
    max_pool_size: int | None = Field(default=None, ge=1, le=500)

    @model_validator(mode="after")
    def valid_endpoints(self) -> Self:
        primary = self.primary_url.get_secret_value().strip()
        replica = (
            self.replica_url.get_secret_value().strip() if self.replica_url else ""
        )
        if not primary or replica == primary:
            raise ValueError(
                "A shard needs a primary URL distinct from the replica URL"
            )
        return self


class CardSharding(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    registry_version: int = Field(default=1, ge=1, le=2**31 - 1)
    legacy_shard_id: str = "legacy"
    shards: dict[str, CardShardEndpoint]
    tenant_assignments: dict[UUID, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_assignments(self) -> Self:
        if self.legacy_shard_id not in self.shards:
            raise ValueError("Catalog legacy shard must appear in the shard registry")
        if any(not name.strip() for name in self.shards):
            raise ValueError("Catalog shard IDs must be nonempty")
        if any(
            not tenant.int or shard not in self.shards
            for tenant, shard in self.tenant_assignments.items()
        ):
            raise ValueError(
                "Catalog tenant assignments require a valid tenant and shard"
            )
        primaries = {
            endpoint.primary_url.get_secret_value() for endpoint in self.shards.values()
        }
        if len(primaries) != len(self.shards):
            raise ValueError("Catalog shards require distinct primary endpoints")
        return self
