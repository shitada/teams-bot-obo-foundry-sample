from __future__ import annotations

from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    entra_tenant_id: str = Field(..., alias="ENTRA_TENANT_ID")
    auth_module_client_id: str = Field(..., alias="AUTH_MODULE_CLIENT_ID")
    auth_module_client_secret: str = Field(..., alias="AUTH_MODULE_CLIENT_SECRET")

    # Accepted audience values (defaults to both api://<client_id> and <client_id>)
    auth_module_audience: str = Field("", alias="AUTH_MODULE_AUDIENCE")

    # Comma-separated allowlists for caller app registration (azp/appid), tenant (tid), and user (oid)
    allowed_caller_app_ids: str = Field("", alias="ALLOWED_CALLER_APP_IDS")
    allowed_tenant_ids: str = Field("", alias="ALLOWED_TENANT_IDS")
    allowed_user_oids: str = Field("", alias="ALLOWED_USER_OIDS")
    required_scope: str = Field("access_as_user", alias="REQUIRED_SCOPE")

    # Downstream target scope for OBO exchange (Microsoft Foundry / Azure AI)
    foundry_obo_scopes: str = Field("https://ai.azure.com/.default", alias="FOUNDRY_OBO_SCOPES")

    # Shared key between APIM and auth-obo-module (optional but recommended when ingress is external)
    apim_shared_secret: str = Field("", alias="APIM_SHARED_SECRET")

    log_level: str = Field("INFO", alias="LOG_LEVEL")

    @property
    def authority(self) -> str:
        return f"https://login.microsoftonline.com/{self.entra_tenant_id}"

    @property
    def jwks_uri(self) -> str:
        return f"https://login.microsoftonline.com/{self.entra_tenant_id}/discovery/v2.0/keys"

    @property
    def accepted_audiences(self) -> list[str]:
        if self.auth_module_audience.strip():
            return _split_csv(self.auth_module_audience)
        return [
            f"api://{self.auth_module_client_id}",
            self.auth_module_client_id,
        ]

    @property
    def allowed_tenants(self) -> set[str]:
        tenants = _split_csv(self.allowed_tenant_ids)
        return set(tenants) if tenants else {self.entra_tenant_id}

    @property
    def allowed_callers(self) -> set[str]:
        return set(_split_csv(self.allowed_caller_app_ids))

    @property
    def allowed_oids(self) -> set[str]:
        return set(_split_csv(self.allowed_user_oids))

    @property
    def obo_scopes(self) -> list[str]:
        return _split_csv(self.foundry_obo_scopes)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
