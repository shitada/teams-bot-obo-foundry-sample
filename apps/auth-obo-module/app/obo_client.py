from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import msal

from .config import Settings


class OboExchangeError(Exception):
    def __init__(
        self,
        message: str,
        error_code: str = "obo_failed",
        status_code: int = 502,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code


@dataclass(frozen=True)
class OboTokenResult:
    access_token: str
    expires_in: int
    token_type: str = "Bearer"


class OboClient:
    """Exchanges a validated user token for a Microsoft Foundry delegated token via Entra ID OBO."""

    def __init__(
        self,
        settings: Settings,
        msal_app: msal.ConfidentialClientApplication | None = None,
    ) -> None:
        self._settings = settings
        self._msal_app = msal_app or msal.ConfidentialClientApplication(
            client_id=settings.auth_module_client_id,
            client_credential=settings.auth_module_client_secret,
            authority=settings.authority,
        )

    def exchange_sync(self, user_assertion: str, scopes: list[str] | None = None) -> OboTokenResult:
        target_scopes = scopes or self._settings.obo_scopes
        result: dict[str, Any] = self._msal_app.acquire_token_on_behalf_of(
            user_assertion=user_assertion,
            scopes=target_scopes,
        )

        if "access_token" not in result:
            error = str(result.get("error") or "obo_failed")
            description = str(result.get("error_description") or "Failed to exchange token via OBO.")
            status_code = 403 if error in {"interaction_required", "consent_required", "invalid_grant"} else 502
            raise OboExchangeError(
                message=f"Entra ID OBO error ({error}): {description}",
                error_code=error,
                status_code=status_code,
            )

        return OboTokenResult(
            access_token=str(result["access_token"]),
            expires_in=int(result.get("expires_in") or 3600),
            token_type=str(result.get("token_type") or "Bearer"),
        )

    async def exchange(self, user_assertion: str, scopes: list[str] | None = None) -> OboTokenResult:
        return await asyncio.to_thread(self.exchange_sync, user_assertion, scopes)
