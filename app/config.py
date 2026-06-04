from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # MongoDB
    mongodb_url: str = "mongodb://localhost:27017"
    mongodb_db: str = "document_insights"

    # Redis
    redis_url: str = "redis://localhost:6379"

    # Worker
    worker_min_delay_seconds: int = 10
    worker_max_delay_seconds: int = 30
    worker_failure_rate: float = 0.10
    worker_poll_interval_seconds: float = 2.0
    worker_max_concurrent: int = 10
    worker_max_retries: int = 3

    # Rate limiting
    rate_limit_max_active: int = 3
    rate_limit_key_ttl_seconds: int = 3600

    # Content cache
    content_cache_ttl_seconds: int = 86400  # 24 hours

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
