from __future__ import annotations

from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Azure Bot Service credentials (SingleTenant recommended)
    microsoft_app_type: str = Field("SingleTenant", alias="MICROSOFT_APP_TYPE")
    microsoft_app_id: str = Field(..., alias="MICROSOFT_APP_ID")
    microsoft_app_password: str = Field(..., alias="MICROSOFT_APP_PASSWORD")
    microsoft_app_tenant_id: str = Field(..., alias="MICROSOFT_APP_TENANT_ID")

    # Azure Bot Service OAuth Connection name configured for Teams SSO -> auth-obo-module
    oauth_connection_name: str = Field("FoundryOboConnection", alias="OAUTH_CONNECTION_NAME")

    # Downstream APIM endpoint fronting Microsoft Foundry Responses API
    apim_responses_url: str = Field(..., alias="APIM_RESPONSES_URL")
    apim_subscription_key: str = Field("", alias="APIM_SUBSCRIPTION_KEY")

    # Target Foundry Agent name (uses agent_reference when set) or fallback model deployment name
    foundry_agent_name: str = Field("", alias="FOUNDRY_AGENT_NAME")
    foundry_model: str = Field("gpt-4.1", alias="FOUNDRY_MODEL")

    # HTTP timeout (seconds) for APIM -> OBO -> Foundry call
    apim_timeout_seconds: float = Field(22.0, alias="APIM_TIMEOUT_SECONDS")

    port: int = Field(3978, alias="PORT")
    log_level: str = Field("INFO", alias="LOG_LEVEL")

    def to_bot_auth_config(self) -> dict[str, str]:
        return {
            "MicrosoftAppType": self.microsoft_app_type,
            "MicrosoftAppId": self.microsoft_app_id,
            "MicrosoftAppPassword": self.microsoft_app_password,
            "MicrosoftAppTenantId": self.microsoft_app_tenant_id,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
