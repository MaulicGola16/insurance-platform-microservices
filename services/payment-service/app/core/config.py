"""Validated settings from environment variables. Fails fast on bad values."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    port: int = Field(8082, ge=1, le=65535)
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=1)
    rabbitmq_url: str = ""  # empty → messaging disabled (tests / local without broker)

    policy_service_url: str = "http://policy-service:8081"
    auth_service_url: str = "http://auth-service:3001"
    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    service_client_id: str = "payment-service"
    service_client_secret: str = ""

    gateway: str = Field("mock", pattern="^mock$")  # only the mock adapter exists in v1
    gateway_timeout_seconds: float = Field(5.0, gt=0, le=60)
    http_timeout_seconds: float = Field(2.0, gt=0, le=30)
    outbox_relay_interval_seconds: float = Field(1.0, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
