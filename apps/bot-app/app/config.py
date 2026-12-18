from __future__ import annotations

from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings for the APIM / Foundry call.

    Bot identity and the Azure Bot OAuth connection are read by the Microsoft 365 Agents SDK directly from:
      CONNECTIONS__SERVICE_CONNECTION__SETTINGS__CLIENTID / CLIENTSECRET / TENANTID
      AGENTAPPLICATION__USERAUTHORIZATION__HANDLERS__FOUNDRY__SETTINGS__AZUREBOTOAUTHCONNECTIONNAME
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Downstream APIM endpoint fronting Microsoft Foundry Responses API
    apim_responses_url: str = Field(..., alias="APIM_RESPONSES_URL")
    apim_subscription_key: str = Field("", alias="APIM_SUBSCRIPTION_KEY")

    # Target Foundry Agent name (uses agent_reference when set) or fallback model deployment name
    foundry_agent_name: str = Field("", alias="FOUNDRY_AGENT_NAME")
    foundry_model: str = Field("gpt-4.1", alias="FOUNDRY_MODEL")

    # HTTP timeout (seconds) for APIM -> OBO -> Foundry call. The Agents SDK acknowledges the activity immediately
    # and replies asynchronously, so this only needs to cover cold starts of APIM / Container Apps.
    apim_timeout_seconds: float = Field(60.0, alias="APIM_TIMEOUT_SECONDS")

    port: int = Field(3978, alias="PORT")
    log_level: str = Field("INFO", alias="LOG_LEVEL")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
