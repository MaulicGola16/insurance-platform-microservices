from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")
    port: int = Field(8006, ge=1, le=65535)
    log_level: str = "INFO"
    database_url: str
    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    rag_service_url: str = "http://rag-service:8004"  # KYC guidelines (RAG); empty -> none
    service_http_timeout_seconds: float = Field(5.0, gt=0, le=60)
    kyc_id_pepper: str = Field("", repr=False)  # HMAC key for ID numbers (ADR-0008)
    # KYC documents: Azure Blob Storage when AZURE_STORAGE_ACCOUNT_NAME is set, else this local directory
    document_storage_path: str = "/data/kyc-documents"
    azure_storage_account_name: str = ""
    azure_storage_account_key: str = Field("", repr=False)
    azure_storage_blob_endpoint: str = ""
    azure_storage_container: str = "kyc-documents"
    storage_timeout_seconds: float = Field(30.0, gt=0, le=300)
    max_upload_bytes: int = Field(5242880, gt=0)
    # AI document check. Empty endpoint -> deterministic pattern / keyword checks only.
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = Field("", repr=False)
    azure_openai_chat_deployment: str = "gpt-4.1-mini"
    verification_timeout_seconds: float = Field(90.0, gt=0, le=300)
    verification_max_tokens: int = Field(1600, ge=200, le=16000)
    # Eligibility (ADR-0008), paise
    kyc_free_limit_paise: int = Field(10_000_000, ge=0)  # Rs 1,00,000
    income_proof_limit_paise: int = Field(50_000_000, ge=0)  # Rs 5,00,000
    income_multiple_health: int = Field(10, ge=1)
    income_multiple_life: int = Field(20, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
