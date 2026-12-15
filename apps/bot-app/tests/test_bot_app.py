from __future__ import annotations

import httpx
import pytest

from app.apim_client import ApimFoundryClient, extract_response_text_and_tools
from app.bot import FoundrySsoBot
from app.config import Settings
from app.main import create_web_app


def _make_settings(**overrides: object) -> Settings:
    data = {
        "MICROSOFT_APP_ID": "22222222-2222-2222-2222-222222222222",
        "MICROSOFT_APP_PASSWORD": "bot-secret",
        "MICROSOFT_APP_TENANT_ID": "00000000-0000-0000-0000-000000000000",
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
