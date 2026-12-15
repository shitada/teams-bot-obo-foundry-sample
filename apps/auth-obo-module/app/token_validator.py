from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import jwt
from jwt import InvalidTokenError, PyJWKClient

from .config import Settings


class TokenValidationError(Exception):
    def __init__(self, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ValidatedUserClaims:
    oid: str
    tid: str
    caller_app_id: str
    upn: str | None
    name: str | None
    scopes: list[str]
    raw_claims: dict[str, Any]


class EntraTokenValidator:
    """Validates incoming Entra ID delegated user access tokens."""

    def __init__(self, settings: Settings, jwks_client: PyJWKClient | None = None) -> None:
        self._settings = settings
        self._jwks_client = jwks_client or PyJWKClient(settings.jwks_uri, cache_keys=True)

    def _valid_issuers(self, tid: str) -> set[str]:
        return {
            f"https://login.microsoftonline.com/{tid}/v2.0",
            f"https://sts.windows.net/{tid}/",
        }

    def validate(self, token: str) -> ValidatedUserClaims:
        try:
            signing_key = self._jwks_client.get_signing_key_from_jwt(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self._settings.accepted_audiences,
                options={
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_aud": True,
                    "verify_iss": False,  # Verified explicitly against allowed tenant issuers below
                },
            )
        except InvalidTokenError as exc:
            raise TokenValidationError(f"Invalid bearer token: {exc}", status_code=401) from exc

        tid = str(claims.get("tid") or "")
        oid = str(claims.get("oid") or "")
        iss = str(claims.get("iss") or "")
        caller_app_id = str(claims.get("azp") or claims.get("appid") or "")

        if not tid or tid not in self._settings.allowed_tenants:
            raise TokenValidationError("Token tenant (tid) is not allowed.", status_code=403)

        if iss not in self._valid_issuers(tid):
            raise TokenValidationError("Token issuer (iss) does not match tenant.", status_code=401)

        if not oid:
            raise TokenValidationError("Token does not contain user object ID (oid).", status_code=403)

        if self._settings.allowed_oids and oid not in self._settings.allowed_oids:
            raise TokenValidationError("User (oid) is not authorized.", status_code=403)

        if self._settings.allowed_callers:
            if not caller_app_id or caller_app_id not in self._settings.allowed_callers:
                raise TokenValidationError(
                    "Caller application (azp/appid) is not registered in allowlist.",
                    status_code=403,
                )

        scp_raw = str(claims.get("scp") or "")
        scopes = [s for s in scp_raw.split(" ") if s]
        required_scope = self._settings.required_scope.strip()
        if required_scope and required_scope not in scopes:
            raise TokenValidationError(
                f"Token missing required delegated scope '{required_scope}'.",
                status_code=403,
            )

        return ValidatedUserClaims(
            oid=oid,
            tid=tid,
            caller_app_id=caller_app_id,
            upn=claims.get("preferred_username") or claims.get("upn"),
            name=claims.get("name"),
            scopes=scopes,
            raw_claims=claims,
        )
