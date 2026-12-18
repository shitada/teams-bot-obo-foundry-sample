from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from aiohttp.test_utils import TestClient, TestServer

from app.agent import FoundryAgent, OAUTH_HANDLER
from app.apim_client import ApimFoundryClient, ApimFoundryError, extract_response_text_and_tools
from app.config import Settings
from app.main import create_web_app


def _make_settings(**overrides: object) -> Settings:
    data = {
        "APIM_RESPONSES_URL": "https://apim.example.azure-api.net/foundry/responses",
        "FOUNDRY_AGENT_NAME": "teams-obo-agent",
    }
    data.update(overrides)
    return Settings(**data)


def test_extract_response_text_and_tools() -> None:
    payload = {
        "id": "resp_123",
        "output": [
            {"type": "code_interpreter_call", "status": "completed"},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "計算結果は 42 です。"}],
            },
        ],
    }
    result = extract_response_text_and_tools(payload)
    assert result.text == "計算結果は 42 です。"
    assert result.response_id == "resp_123"
    assert result.tools_used == ["code_interpreter_call"]


@pytest.mark.asyncio
async def test_apim_client_sends_bearer_and_agent_reference() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = request.read().decode("utf-8")
        return httpx.Response(
            200,
            json={
                "id": "resp_456",
                "output_text": "こんにちは！ツールで計算しました。",
                "output": [{"type": "code_interpreter_call"}],
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = ApimFoundryClient(_make_settings(), http_client=http_client)
        result = await client.call_responses("user-delegated-jwt", "1+1を計算して")

    assert captured["auth"] == "Bearer user-delegated-jwt"
    assert '"agent_reference"' in str(captured["body"])
    assert '"teams-obo-agent"' in str(captured["body"])
    assert result.text == "こんにちは！ツールで計算しました。"
    assert result.tools_used == ["code_interpreter_call"]


class _FakeContext:
    def __init__(self, text: str) -> None:
        self.activity = SimpleNamespace(text=text)
        self.sent: list[str] = []

    async def send_activity(self, message: str) -> None:
        self.sent.append(message)


class _FakeAuth:
    def __init__(self, token: str | None) -> None:
        self._token = token
        self.signed_out: list[str] = []

    async def get_token(self, _context: object, handler: str) -> SimpleNamespace:
        assert handler == OAUTH_HANDLER
        return SimpleNamespace(token=self._token)

    async def sign_out(self, _context: object, handler: str) -> None:
        self.signed_out.append(handler)


class _FakeApim:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self._result = result
        self._error = error
        self.calls: list[tuple[str, str]] = []

    async def call_responses(self, user_token: str, user_message: str) -> object:
        self.calls.append((user_token, user_message))
        if self._error:
            raise self._error
        return self._result


def _agent(token: str | None, apim: _FakeApim) -> tuple[FoundryAgent, _FakeAuth]:
    auth = _FakeAuth(token)
    return FoundryAgent(SimpleNamespace(auth=auth), apim), auth  # type: ignore[arg-type]


async def test_on_message_calls_apim_with_user_token_and_appends_tools() -> None:
    apim = _FakeApim(SimpleNamespace(text="合計は1060です。", tools_used=["code_interpreter_call"]))
    agent, _ = _agent("user-jwt", apim)
    ctx = _FakeContext("素数の合計を計算して")

    await agent.on_message(ctx, None)  # type: ignore[arg-type]

    assert apim.calls == [("user-jwt", "素数の合計を計算して")]
    assert "合計は1060です。" in ctx.sent[0]
    assert "使用ツール: code_interpreter_call" in ctx.sent[0]


async def test_on_message_without_token_does_not_call_apim() -> None:
    apim = _FakeApim()
    agent, _ = _agent(None, apim)
    ctx = _FakeContext("hello")

    await agent.on_message(ctx, None)  # type: ignore[arg-type]

    assert apim.calls == []
    assert "サインイン" in ctx.sent[0]


async def test_on_message_403_suggests_logout() -> None:
    apim = _FakeApim(error=ApimFoundryError("denied", status_code=403))
    agent, _ = _agent("user-jwt", apim)
    ctx = _FakeContext("hello")

    await agent.on_message(ctx, None)  # type: ignore[arg-type]

    assert "HTTP 403" in ctx.sent[0]
    assert "logout" in ctx.sent[0]


async def test_on_logout_signs_out() -> None:
    agent, auth = _agent("user-jwt", _FakeApim())
    ctx = _FakeContext("logout")

    await agent.on_logout(ctx, None)  # type: ignore[arg-type]

    assert auth.signed_out == [OAUTH_HANDLER]


async def test_web_app_healthz_is_open_and_messages_requires_jwt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONNECTIONS__SERVICE_CONNECTION__SETTINGS__CLIENTID", "22222222-2222-2222-2222-222222222222")
    monkeypatch.setenv("CONNECTIONS__SERVICE_CONNECTION__SETTINGS__CLIENTSECRET", "dummy-secret")
    monkeypatch.setenv("CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setenv(
        f"AGENTAPPLICATION__USERAUTHORIZATION__HANDLERS__{OAUTH_HANDLER}__SETTINGS__AZUREBOTOAUTHCONNECTIONNAME",
        "TestConnection",
    )

    async with TestClient(TestServer(create_web_app(_make_settings()))) as client:
        health = await client.get("/healthz")
        assert health.status == 200

        unauthenticated = await client.post("/api/messages", json={"type": "message"})
        assert unauthenticated.status == 401
