from __future__ import annotations

import logging
from typing import Any

from botbuilder.core import ActivityHandler, CardFactory, InvokeResponse, MessageFactory, TurnContext
from botbuilder.schema import (
    ActionTypes,
    Activity,
    ActivityTypes,
    CardAction,
    OAuthCard,
    TokenExchangeInvokeResponse,
)
from botframework.connector.auth import UserTokenClient
from botframework.connector.token_api.models import TokenExchangeRequest

from .apim_client import ApimFoundryClient, ApimFoundryError
from .config import Settings

logger = logging.getLogger("teams_bot_app")


class FoundrySsoBot(ActivityHandler):
    """Teams Bot handling Teams SSO (signin/tokenExchange) and forwarding to APIM -> OBO -> Foundry."""

    def __init__(self, settings: Settings, apim_client: ApimFoundryClient) -> None:
        self._settings = settings
        self._apim_client = apim_client
        # In-memory pending message store keyed by (conversation_id, user_id) for seamless SSO resumption
        self._pending_messages: dict[tuple[str, str], str] = {}
        self._processed_exchange_ids: set[str] = set()

    def _key(self, turn_context: TurnContext) -> tuple[str, str]:
        conv_id = turn_context.activity.conversation.id if turn_context.activity.conversation else ""
        user_id = turn_context.activity.from_property.id if turn_context.activity.from_property else ""
        return (conv_id, user_id)

    def _get_user_token_client(self, turn_context: TurnContext) -> UserTokenClient:
        client = turn_context.turn_state.get(UserTokenClient.__name__)
        if client is None:
            raise RuntimeError("UserTokenClient is not available in turn_state.")
        return client

    async def _send_oauth_card(self, turn_context: TurnContext) -> None:
        user_token_client = self._get_user_token_client(turn_context)
        sign_in_resource = await user_token_client.get_sign_in_resource(
            self._settings.oauth_connection_name,
            turn_context.activity,
            None,
        )
        card = OAuthCard(
            text="Foundry を利用するためサインインを確認しています。",
            connection_name=self._settings.oauth_connection_name,
            buttons=[
                CardAction(
                    title="サインイン",
                    type=ActionTypes.signin,
                    value=sign_in_resource.sign_in_link,
                )
            ],
            token_exchange_resource=sign_in_resource.token_exchange_resource,
            token_post_resource=sign_in_resource.token_post_resource,
        )
        await turn_context.send_activity(
            MessageFactory.attachment(CardFactory.oauth_card(card))
        )

    async def _invoke_foundry_and_reply(
        self,
        turn_context: TurnContext,
        user_token: str,
        user_message: str,
    ) -> None:
        await turn_context.send_activity(Activity(type=ActivityTypes.typing))
        try:
            result = await self._apim_client.call_responses(
                user_token=user_token,
                user_message=user_message,
            )
        except ApimFoundryError as exc:
            logger.error("APIM/Foundry error: %s", exc)
            if exc.status_code in {401, 403}:
                await turn_context.send_activity(
                    f"認証・認可エラーが発生しました（HTTP {exc.status_code}）。`logout` を送信して再サインインをお試しください。\n\n詳細: {exc}"
                )
            else:
                await turn_context.send_activity(f"Foundry 呼び出しでエラーが発生しました: {exc}")
            return
        except Exception as exc:
            logger.exception("Unexpected error calling APIM/Foundry")
            await turn_context.send_activity(f"予期しないエラーが発生しました: {exc}")
            return

        reply_text = result.text
        if result.tools_used:
            tools_str = ", ".join(result.tools_used)
            reply_text = f"{reply_text}\n\n---\n_使用ツール: {tools_str}_"

        await turn_context.send_activity(reply_text)

    async def on_message_activity(self, turn_context: TurnContext) -> None:
        text = (turn_context.activity.text or "").strip()
        if not text:
            return

        user_token_client = self._get_user_token_client(turn_context)
        user_id = turn_context.activity.from_property.id
        channel_id = turn_context.activity.channel_id

        if text.lower() in {"logout", "/logout", "signout", "/signout"}:
            await user_token_client.sign_out_user(
                user_id,
                self._settings.oauth_connection_name,
                channel_id,
            )
            self._pending_messages.pop(self._key(turn_context), None)
            await turn_context.send_activity("サインアウトしました。次のメッセージで再度 SSO を実行します。")
            return

        token_response = await user_token_client.get_user_token(
            user_id,
            self._settings.oauth_connection_name,
            channel_id,
            None,
        )

        if token_response and token_response.token:
            await self._invoke_foundry_and_reply(turn_context, token_response.token, text)
            return

        # No cached token yet -> store pending user message and trigger Teams SSO via OAuthCard
        self._pending_messages[self._key(turn_context)] = text
        await self._send_oauth_card(turn_context)

    async def on_invoke_activity(self, turn_context: TurnContext) -> InvokeResponse:
        name = turn_context.activity.name
        if name == "signin/tokenExchange":
            return await self._handle_token_exchange(turn_context)
        if name == "signin/verifyState":
            return await self._handle_verify_state(turn_context)
        return await super().on_invoke_activity(turn_context)

    async def _handle_token_exchange(self, turn_context: TurnContext) -> InvokeResponse:
        value: dict[str, Any] = turn_context.activity.value or {}
        exchange_id = str(value.get("id") or "")
        exchangeable_token = str(value.get("token") or "")

        if exchange_id and exchange_id in self._processed_exchange_ids:
            return InvokeResponse(status=200)

        user_token_client = self._get_user_token_client(turn_context)
        user_id = turn_context.activity.from_property.id
        channel_id = turn_context.activity.channel_id

        try:
            token_response = await user_token_client.exchange_token(
                user_id,
                self._settings.oauth_connection_name,
                channel_id,
                TokenExchangeRequest(token=exchangeable_token),
            )
        except Exception as exc:
            logger.warning("Teams SSO token exchange failed (falling back to consent): %s", exc)
            return InvokeResponse(
                status=412,
                body=TokenExchangeInvokeResponse(
                    id=exchange_id,
                    connection_name=self._settings.oauth_connection_name,
                    failure_detail=f"Token exchange failed: {exc}",
                ).serialize(),
            )

        if not token_response or not token_response.token:
            return InvokeResponse(
                status=412,
                body=TokenExchangeInvokeResponse(
                    id=exchange_id,
                    connection_name=self._settings.oauth_connection_name,
                    failure_detail="Unable to exchange token.",
                ).serialize(),
            )

        if exchange_id:
            self._processed_exchange_ids.add(exchange_id)

        pending = self._pending_messages.pop(self._key(turn_context), None)
        if pending:
            await self._invoke_foundry_and_reply(turn_context, token_response.token, pending)

        return InvokeResponse(status=200)

    async def _handle_verify_state(self, turn_context: TurnContext) -> InvokeResponse:
        value: dict[str, Any] = turn_context.activity.value or {}
        magic_code = str(value.get("state") or "")

        user_token_client = self._get_user_token_client(turn_context)
        user_id = turn_context.activity.from_property.id
        channel_id = turn_context.activity.channel_id

        token_response = await user_token_client.get_user_token(
            user_id,
            self._settings.oauth_connection_name,
            channel_id,
            magic_code or None,
        )

        if token_response and token_response.token:
            pending = self._pending_messages.pop(self._key(turn_context), None)
            if pending:
                await self._invoke_foundry_and_reply(turn_context, token_response.token, pending)
            else:
                await turn_context.send_activity("サインインが完了しました。メッセージを送信してください。")

        return InvokeResponse(status=200)
