from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.obo_client import OboClient, OboExchangeError, OboTokenResult
from app.token_validator import EntraTokenValidator

TENANT_ID = "00000000-0000-0000-0000-000000000000"
AUTH_CLIENT_ID = "11111111-1111-1111-1111-111111111111"
BOT_CLIENT_ID = "22222222-2222-2222-2222-222222222222"
USER_OID = "33333333-3333-3333-3333-333333333333"


@dataclass
class _DummySigningKey:
    key: Any


class _FakeJwksClient:
    def __init__(self, public_key: Any) -> None:
        self._public_key = public_key

    def get_signing_key_from_jwt(self, token: str) -> _DummySigningKey:
        return _DummySigningKey(key=self._public_key)


class _FakeOboClient(OboClient):
    def __init__(self, should_fail: bool = False) -> None:
        self._should_fail = should_fail
        self.last_assertion: str | None = None
        self.last_scopes: list[str] | None = None

    async def exchange(self, user_assertion: str, scopes: list[str] | None = None) -> OboTokenResult:
        self.last_assertion = user_assertion
        self.last_scopes = scopes
        if self._should_fail:
            raise OboExchangeError("Consent required", error_code="consent_required", status_code=403)
        return OboTokenResult(access_token="foundry-obo-access-token", expires_in=3599)


def _generate_keypair() -> tuple[Any, Any]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


def _make_settings(**overrides: Any) -> Settings:
    data = {
        "ENTRA_TENANT_ID": TENANT_ID,
        "AUTH_MODULE_CLIENT_ID": AUTH_CLIENT_ID,
        "AUTH_MODULE_CLIENT_SECRET": "dummy-secret",
        "ALLOWED_CALLER_APP_IDS": BOT_CLIENT_ID,
        "APIM_SHARED_SECRET": "apim-secret-key",
    }
    data.update(overrides)
    return Settings(**data)


def _sign_token(private_key: Any, claims: dict[str, Any]) -> str:
    now = int(time.time())
    payload = {
        "iss": f"https://login.microsoftonline.com/{TENANT_ID}/v2.0",
        "aud": f"api://{AUTH_CLIENT_ID}",
        "tid": TENANT_ID,
        "oid": USER_OID,
        "azp": BOT_CLIENT_ID,
        "scp": "access_as_user",
        "preferred_username": "alice@contoso.onmicrosoft.com",
        "name": "Alice",
        "nbf": now - 10,
        "exp": now + 600,
    }
    payload.update(claims)
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "test-kid"})


def test_obo_token_exchange_success() -> None:
    private_key, public_key = _generate_keypair()
    settings = _make_settings()
    validator = EntraTokenValidator(settings, jwks_client=_FakeJwksClient(public_key))  # type: ignore[arg-type]
    obo_client = _FakeOboClient()
    client = TestClient(create_app(settings=settings, validator=validator, obo_client=obo_client))

    user_jwt = _sign_token(private_key, {})
    resp = client.post(
        "/obo/token",
        headers={
            "Authorization": f"Bearer {user_jwt}",
            "X-Auth-Module-Key": "apim-secret-key",
        },
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["access_token"] == "foundry-obo-access-token"
    assert data["user"]["oid"] == USER_OID
    assert data["user"]["tid"] == TENANT_ID
    assert data["user"]["caller_app_id"] == BOT_CLIENT_ID
    assert obo_client.last_assertion == user_jwt


def test_obo_rejects_unregistered_caller_app() -> None:
    private_key, public_key = _generate_keypair()
    settings = _make_settings()
    validator = EntraTokenValidator(settings, jwks_client=_FakeJwksClient(public_key))  # type: ignore[arg-type]
    client = TestClient(create_app(settings=settings, validator=validator, obo_client=_FakeOboClient()))

    user_jwt = _sign_token(private_key, {"azp": "99999999-9999-9999-9999-999999999999"})
    resp = client.post(
        "/obo/token",
        headers={
            "Authorization": f"Bearer {user_jwt}",
            "X-Auth-Module-Key": "apim-secret-key",
        },
    )

    assert resp.status_code == 403
    assert "allowlist" in resp.json()["detail"]


def test_obo_rejects_wrong_tenant() -> None:
    private_key, public_key = _generate_keypair()
    settings = _make_settings()
    validator = EntraTokenValidator(settings, jwks_client=_FakeJwksClient(public_key))  # type: ignore[arg-type]
    client = TestClient(create_app(settings=settings, validator=validator, obo_client=_FakeOboClient()))

    other_tid = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    user_jwt = _sign_token(
        private_key,
        {"tid": other_tid, "iss": f"https://login.microsoftonline.com/{other_tid}/v2.0"},
    )
    resp = client.post(
        "/obo/token",
        headers={
            "Authorization": f"Bearer {user_jwt}",
            "X-Auth-Module-Key": "apim-secret-key",
        },
    )

    assert resp.status_code == 403
    assert "tenant" in resp.json()["detail"].lower()


def test_obo_rejects_missing_apim_shared_secret() -> None:
    private_key, public_key = _generate_keypair()
    settings = _make_settings()
    validator = EntraTokenValidator(settings, jwks_client=_FakeJwksClient(public_key))  # type: ignore[arg-type]
    client = TestClient(create_app(settings=settings, validator=validator, obo_client=_FakeOboClient()))

    user_jwt = _sign_token(private_key, {})
    resp = client.post("/obo/token", headers={"Authorization": f"Bearer {user_jwt}"})

    assert resp.status_code == 401
