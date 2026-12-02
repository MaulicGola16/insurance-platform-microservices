"""Validated settings from environment variables (T-02). Fails fast on bad values."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    port: int = Field(8001, ge=1, le=65535)
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=1)
    redis_url: str = Field(..., min_length=1)

    catalog_service_url: str = "http://catalog-service:3002"
    auth_service_url: str = "http://auth-service:3001"
    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    policy_service_client_id: str = "policy-service"

    quote_ttl_seconds: int = Field(1800, ge=1)
    saved_quote_ttl_days: int = Field(30, ge=1)
    plan_cache_ttl_seconds: int = Field(60, ge=0)
    http_timeout_seconds: float = Field(2.0, gt=0, le=30)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
