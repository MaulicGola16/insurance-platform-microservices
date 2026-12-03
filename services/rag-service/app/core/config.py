"""Validated settings from environment variables. Fails fast on bad values."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    port: int = Field(8004, ge=1, le=65535)
    log_level: str = "INFO"

    database_url: str = Field(..., min_length=1)

    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"

    # Azure OpenAI (Foundry). Empty endpoint → local fallback (ADR-0005).
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = Field("", repr=False)
    azure_openai_chat_deployment: str = "gpt-4.1-mini"
    azure_openai_embedding_deployment: str = "text-embedding-3-small"
    embedding_dimensions: int = Field(1536, ge=1536, le=1536)  # column is vector(1536)
    llm_timeout_seconds: float = Field(30.0, gt=0, le=300)
    llm_max_completion_tokens: int = Field(800, ge=50, le=16_000)

    # None → per-mode default (see min_score property)
    rag_min_score: float | None = Field(None, ge=0, le=1)
    rag_top_k: int = Field(5, ge=1, le=10)
    # Original uploads: Azure Blob Storage when AZURE_STORAGE_ACCOUNT_NAME is set, else this local directory
    document_storage_path: str = "/data/knowledge-documents"
    azure_storage_account_name: str = ""
    azure_storage_account_key: str = Field("", repr=False)
    azure_storage_blob_endpoint: str = ""  # empty -> https://<account>.blob.core.windows.net
    azure_storage_container: str = "knowledge-documents"
    storage_timeout_seconds: float = Field(30.0, gt=0, le=300)
    max_upload_bytes: int = Field(10_485_760, ge=1024, le=104_857_600)
    seed_on_start: bool = False

    @field_validator("rag_min_score", mode="before")
    @classmethod
    def _empty_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def use_azure(self) -> bool:
        return bool(self.azure_openai_endpoint.strip())

    @property
    def min_score(self) -> float:
        """Real embeddings score related text ~0.3-0.6; hashed bag-of-words overlaps score lower."""
        if self.rag_min_score is not None:
            return self.rag_min_score
        return 0.25 if self.use_azure else 0.08


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
