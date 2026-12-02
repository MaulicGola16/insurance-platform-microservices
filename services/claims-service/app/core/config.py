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
    document_storage_path: str = "/data/claim-documents"
    max_upload_bytes: int = Field(10485760, gt=0)

@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
