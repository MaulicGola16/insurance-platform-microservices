"""Validated settings from environment variables. Fails fast on bad values."""

import os
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# BR-17 / ADR-0013 §2: LangSmith tracing would send prompts and records off the platform. Always off,
# whatever the environment says (set on import, before any LangChain object is created).
for _var in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
    os.environ[_var] = "false"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    port: int = Field(8005, ge=1, le=65535)
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=1)

    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"

    auth_service_url: str = "http://auth-service:3001"  # customer directory for staff (ADR-0014)
    rag_service_url: str = "http://rag-service:8004"
    catalog_service_url: str = "http://catalog-service:3002"
    policy_service_url: str = "http://policy-service:8081"
    claims_service_url: str = "http://claims-service:8003"
    payment_service_url: str = "http://payment-service:8082"
    kyc_service_url: str = "http://kyc-service:8006"  # empty -> no eligibility hints in the policy finder
    http_timeout_seconds: float = Field(5.0, gt=0, le=60)

    # Azure OpenAI (Foundry). Empty endpoint → deterministic local fallback (ADR-0005).
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = Field("", repr=False)
    azure_openai_chat_deployment: str = "gpt-4.1-mini"
    llm_timeout_seconds: float = Field(30.0, gt=0, le=300)
    llm_max_completion_tokens: int = Field(800, ge=64, le=16_000)

    agent_max_steps: int = Field(5, ge=1, le=10)
    conversation_history_turns: int = Field(10, ge=0, le=50)

    # Multi-agent graph (ADR-0013)
    graph_recursion_limit: int = Field(40, ge=10, le=200)
    graph_checkpoint_ttl_days: int = Field(30, ge=1, le=365)

    # In-house engine and memory (ADR-0014)
    engine_enabled: bool = True  # false → every message goes to the LLM graph (memory still on)
    engine_confidence_threshold: float = Field(0.45, ge=0, le=1)
    memory_retention_days: int = Field(180, ge=1, le=3650)
    memory_episodes_recalled: int = Field(3, ge=0, le=10)

    @field_validator(
        "auth_service_url",
        "rag_service_url",
        "catalog_service_url",
        "policy_service_url",
        "claims_service_url",
        "payment_service_url",
    )
    @classmethod
    def _http_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("must be an http(s) URL")
        return v.rstrip("/")

    @field_validator("azure_openai_endpoint")
    @classmethod
    def _endpoint(cls, v: str) -> str:
        v = v.strip()
        if v and not v.startswith("https://"):
            raise ValueError("must be an https URL")
        return v

    @property
    def llm_enabled(self) -> bool:
        return bool(self.azure_openai_endpoint)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
