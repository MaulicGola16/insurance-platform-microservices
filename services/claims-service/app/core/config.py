from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")
    port: int = Field(8003, ge=1, le=65535)
    log_level: str = "INFO"
    database_url: str
    rabbitmq_url: str = ""
    auth_base_url: str = "http://auth-service:3001"
    auth_jwks_url: str = "http://auth-service:3001/.well-known/jwks.json"
    policy_service_url: str = "http://policy-service:8081"
    jwt_issuer: str = "insurance-auth"
    jwt_audience: str = "insurance-platform"
    service_client_id: str = "claims-service"
    service_client_secret: str = ""
    # Claim documents: Azure Blob Storage when AZURE_STORAGE_ACCOUNT_NAME is set, else this local directory
    document_storage_path: str = "/data/claim-documents"
    azure_storage_account_name: str = ""
    azure_storage_account_key: str = Field("", repr=False)
    azure_storage_blob_endpoint: str = ""  # empty -> https://<account>.blob.core.windows.net
    azure_storage_container: str = "claim-documents"
    storage_timeout_seconds: float = Field(30.0, gt=0, le=300)
    max_upload_bytes: int = Field(10485760, gt=0)

@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
