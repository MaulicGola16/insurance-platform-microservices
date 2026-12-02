"""Validated settings from environment variables (fail fast)."""

from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def parse_service_clients(raw: str | None) -> dict[str, str]:
    """Parses "clientA=secretA,clientB=secretB" (BR-14)."""
    clients: dict[str, str] = {}
    if not raw:
        return clients
    for pair in raw.split(","):
        client_id, sep, secret = pair.partition("=")
        client_id, secret = client_id.strip(), secret.strip()
        if not sep or not client_id:
            raise ValueError("SERVICE_CLIENT_SECRETS entries must be clientId=secret")
        if len(secret) < 8:
            raise ValueError(f'Invalid service client entry for "{client_id}"')
        clients[client_id] = secret
    return clients


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    app_env: str = "development"
    port: int = Field(3001, ge=1, le=65535)
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=1)
    jwt_private_key_path: str = Field(..., min_length=1)
    jwt_key_id: str = Field(..., min_length=1)
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    access_token_ttl_seconds: int = Field(900, ge=60, le=3600)
    refresh_token_ttl_days: int = Field(7, ge=1, le=90)

    bcrypt_cost: int = Field(12, ge=4, le=15)
    lockout_threshold: int = Field(5, ge=1, le=100)
    lockout_minutes: int = Field(15, ge=1, le=1440)

    service_client_secrets: str = ""
    service_token_ttl_seconds: int = Field(300, ge=30, le=3600)

    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None
    seed_on_start: bool = False

    @model_validator(mode="after")
    def _checks(self) -> "Settings":
        if self.app_env == "production" and self.bcrypt_cost < 12:
            raise ValueError("BCRYPT_COST must be >= 12 in production")
        parse_service_clients(self.service_client_secrets)
        return self

    @property
    def service_clients(self) -> dict[str, str]:
        return parse_service_clients(self.service_client_secrets)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
