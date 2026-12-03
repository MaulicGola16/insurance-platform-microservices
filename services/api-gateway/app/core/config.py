"""Validated settings from environment variables (T-03). Same variable names as the former Node gateway."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    port: int = Field(8080, ge=1, le=65535)
    log_level: str = "INFO"

    auth_url: str = "http://auth-service:3001"
    catalog_url: str = "http://catalog-service:3002"
    quote_url: str = "http://quote-service:8001"
    policy_url: str = "http://policy-service:8081"
    payment_url: str = "http://payment-service:8082"
    claims_url: str = "http://claims-service:8003"
    notification_url: str = "http://notification-service:8002"
    rag_url: str = "http://rag-service:8004"
    agent_url: str = "http://agent-service:8005"
    kyc_url: str = "http://kyc-service:8006"

    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    jwks_cache_ms: int = Field(600_000, ge=1_000, le=86_400_000)
    jwks_cooldown_ms: int = Field(30_000, ge=0, le=3_600_000)

    redis_url: str | None = None
    rate_limit_global_per_min: int = Field(100, ge=1, le=100_000)
    rate_limit_auth_per_min: int = Field(10, ge=1, le=100_000)
    rate_limit_anon_quote_per_min: int = Field(30, ge=1, le=100_000)
    rate_limit_payment_per_min: int = Field(10, ge=1, le=100_000)
    rate_limit_assistant_per_min: int = Field(20, ge=1, le=100_000)
    rate_limit_fail_open: bool = True

    cors_origins: str = "http://localhost:5173,http://localhost:5174"
    upstream_timeout_ms: int = Field(10_000, ge=100, le=120_000)
    ai_upstream_timeout_ms: int = Field(90_000, ge=100, le=300_000)
    max_body_bytes: int = Field(1_048_576, ge=1_024, le=104_857_600)
    max_upload_bytes: int = Field(11_534_336, ge=1_024, le=104_857_600)
    trust_proxy: bool = False

    @field_validator("redis_url", mode="before")
    @classmethod
    def _empty_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator(
        "auth_url",
        "catalog_url",
        "quote_url",
        "policy_url",
        "payment_url",
        "claims_url",
        "notification_url",
        "rag_url",
        "agent_url",
        "kyc_url",
        "auth_jwks_url",
    )
    @classmethod
    def _http_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("must be an http(s) URL")
        return v.rstrip("/")

    @property
    def upstreams(self) -> dict[str, str]:
        return {
            "auth": self.auth_url,
            "catalog": self.catalog_url,
            "quote": self.quote_url,
            "policy": self.policy_url,
            "payment": self.payment_url,
            "claims": self.claims_url,
            "notification": self.notification_url,
            "rag": self.rag_url,
            "agent": self.agent_url,
            "kyc": self.kyc_url,
        }

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
