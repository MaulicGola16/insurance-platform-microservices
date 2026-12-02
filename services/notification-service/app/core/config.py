"""Validated settings from environment variables (T-03). Fails fast on bad values."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    port: int = Field(8002, ge=1, le=65535)
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=1)
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/"

    auth_service_url: str = "http://auth-service:3001"
    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    service_client_id: str = "notification-service"
    service_client_secret: str = ""

    smtp_host: str = "localhost"
    smtp_port: int = Field(1025, ge=1, le=65535)
    mail_from: str = "no-reply@insurance.local"

    # BR-4: max 3 attempts, backoff 2 s / 8 s between tries (the 3rd failure is final)
    max_attempts: int = Field(3, ge=1, le=10)
    send_backoff_seconds: list[float] = [2.0, 8.0, 32.0]
    http_timeout_seconds: float = Field(2.0, gt=0, le=30)
    # broker-level redeliveries for transient failures (e.g. auth-service down) before DLQ
    max_message_retries: int = Field(3, ge=0, le=10)

    @field_validator("send_backoff_seconds", mode="before")
    @classmethod
    def _parse_backoff(cls, v: object) -> object:
        if isinstance(v, str):
            return [float(x) for x in v.split(",") if x.strip()]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
