from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings


class ApimFoundryError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class FoundryResponseResult:
    text: str
    response_id: str | None
    tools_used: list[str]
    raw: dict[str, Any]


def extract_response_text_and_tools(payload: dict[str, Any]) -> FoundryResponseResult:
    """Extracts assistant text and tool invocation names from a Foundry Responses API payload."""
    text_parts: list[str] = []
    tools_used: list[str] = []

    if isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
        text_parts.append(payload["output_text"].strip())

    for item in payload.get("output", []) or []:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "")

        if item_type.endswith("_call") or item_type in {
            "code_interpreter_call",
            "file_search_call",
            "web_search_call",
            "function_call",
            "mcp_call",
        }:
            tool_label = str(item.get("name") or item_type)
            if tool_label not in tools_used:
                tools_used.append(tool_label)

        if item_type == "message" and not text_parts:
            for block in item.get("content", []) or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") in {"output_text", "text"} and isinstance(block.get("text"), str):
                    text_parts.append(block["text"].strip())

    combined = "\n\n".join(part for part in text_parts if part)
    if not combined:
        combined = "(Foundry からテキスト応答を取得できませんでした)"

    return FoundryResponseResult(
        text=combined,
        response_id=payload.get("id"),
        tools_used=tools_used,
        raw=payload,
    )


class ApimFoundryClient:
    """Calls Microsoft Foundry Responses API through APIM using the user's delegated bearer token."""

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._http_client = http_client

    def build_request_body(self, user_message: str) -> dict[str, Any]:
        body: dict[str, Any] = {
            "input": [{"role": "user", "content": user_message}],
        }
        if self._settings.foundry_agent_name.strip():
            body["agent_reference"] = {
                "name": self._settings.foundry_agent_name.strip(),
                "type": "agent_reference",
            }
        else:
            body["model"] = self._settings.foundry_model
        return body

    async def call_responses(self, user_token: str, user_message: str) -> FoundryResponseResult:
        headers = {
            "Authorization": f"Bearer {user_token}",
            "Content-Type": "application/json",
        }
        if self._settings.apim_subscription_key.strip():
            headers["Ocp-Apim-Subscription-Key"] = self._settings.apim_subscription_key.strip()

        body = self.build_request_body(user_message)

        if self._http_client is not None:
            resp = await self._http_client.post(
                self._settings.apim_responses_url,
                headers=headers,
                json=body,
                timeout=self._settings.apim_timeout_seconds,
            )
        else:
            async with httpx.AsyncClient(timeout=self._settings.apim_timeout_seconds) as client:
                resp = await client.post(
                    self._settings.apim_responses_url,
                    headers=headers,
                    json=body,
                )

        if resp.status_code >= 400:
            detail = resp.text[:400]
            raise ApimFoundryError(
                f"APIM/Foundry call failed ({resp.status_code}): {detail}",
                status_code=resp.status_code,
            )

        return extract_response_text_and_tools(resp.json())
