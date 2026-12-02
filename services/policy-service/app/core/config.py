"""Validated settings from environment variables. Fails fast on bad values."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    port: int = Field(8081, ge=1, le=65535)
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=1)
    # empty → messaging disabled (tests drive the relay and handlers directly)
    rabbitmq_url: str = ""

    auth_service_url: str = "http://auth-service:3001"
    quote_service_url: str = "http://quote-service:8001"
    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    service_client_id: str = "policy-service"
    service_client_secret: str = ""

    documents_dir: str = "/data/policy-documents"
    unpaid_timeout_hours: int = Field(24, ge=1)
    grace_days: int = Field(15, ge=0)
    seed_on_start: bool = False

    http_timeout_seconds: float = Field(2.0, gt=0, le=30)
    relay_interval_seconds: float = Field(1.0, gt=0)
    sweep_interval_seconds: float = Field(300.0, gt=0)  # unpaid timeout + missing PDFs (BR-12)
    daily_jobs_interval_seconds: float = Field(3600.0, gt=0)  # reminders + expiry; idempotent


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
