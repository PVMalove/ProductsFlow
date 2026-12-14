from pydantic import BaseModel, Field


class CardCacheOptions(BaseModel):
    view_version: str = Field(default="v1", pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    card_ttl_seconds: int = Field(default=20, ge=1, le=3600)
    first_page_ttl_seconds: int = Field(default=15, ge=1, le=3600)
    ttl_jitter_seconds: int = Field(default=4, ge=0, le=300)
    max_visibility_budget_seconds: int = Field(default=30, ge=1, le=3600)
    max_cache_entry_bytes: int = Field(default=256 * 1024, ge=1024, le=4 * 1024 * 1024)
    lease_duration_ms: int = Field(default=3000, ge=100, le=60_000)
    follower_wait_ms: int = Field(default=1500, ge=50, le=30_000)
    follower_poll_ms: int = Field(default=40, ge=5, le=2000)
    source_timeout_seconds: int = Field(default=5, ge=1, le=60)
    max_concurrent_loads: int = Field(default=64, ge=1, le=1024)
    concurrency_wait_ms: int = Field(default=250, ge=10, le=10_000)
