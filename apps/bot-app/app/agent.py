from __future__ import annotations

import logging
import re
from os import environ

from microsoft_agents.activity import ActivityTypes, load_configuration_from_env
from microsoft_agents.activity.config import Configuration
from microsoft_agents.authentication.msal import MsalConnectionManager
from microsoft_agents.hosting.aiohttp import CloudAdapter
from microsoft_agents.hosting.core import (
    AgentApplication,
    ApplicationOptions,
    Authorization,
    MemoryStorage,
    TurnContext,
    TurnState,
)

from .apim_client import ApimFoundryClient, ApimFoundryError
from .config import Settings

logger = logging.getLogger("teams_bot_app")

# Handler name. Must match AGENTAPPLICATION__USERAUTHORIZATION__HANDLERS__<NAME>__SETTINGS__AZUREBOTOAUTHCONNECTIONNAME
OAUTH_HANDLER = "FOUNDRY"

LOGOUT_PATTERN = re.compile(r"^/?(logout|signout)$", re.IGNORECASE)


class FoundryAgent:
    """Message handlers. Teams SSO (signin/tokenExchange) and typing are handled by the Agents SDK."""

    def __init__(self, app: AgentApplication, apim_client: ApimFoundryClient) -> None:
        self._app = app
        self._apim_client = apim_client

    async def on_logout(self, context: TurnContext, _state: TurnState) -> None:
        await self._app.auth.sign_out(context, OAUTH_HANDLER)
        await context.send_activity("サインアウトしました。次のメッセージで再度 SSO を実行します。")

    async def on_message(self, context: TurnContext, _state: TurnState) -> None:
        text = (context.activity.text or "").strip()
        if not text:
            return

        # The SDK has already completed sign-in (and replayed this message afterwards) for routes with auth_handlers.
        token_response = await self._app.auth.get_token(context, OAUTH_HANDLER)
        if not token_response or not token_response.token:
            await context.send_activity("サインインが完了していません。もう一度メッセージを送信してください。")
            return

        try:
            result = await self._apim_client.call_responses(
                user_token=token_response.token,
                user_message=text,
            )
        except ApimFoundryError as exc:
            logger.error("APIM/Foundry error: %s", exc)
            if exc.status_code in {401, 403}:
                await context.send_activity(
                    f"認証・認可エラーが発生しました（HTTP {exc.status_code}）。`logout` を送信して再サインインをお試しください。\n\n詳細: {exc}"
                )
            else:
                await context.send_activity(f"Foundry 呼び出しでエラーが発生しました: {exc}")
            return
        except Exception as exc:
            logger.exception("Unexpected error calling APIM/Foundry")
            await context.send_activity(f"予期しないエラーが発生しました: {exc}")
            return

        reply_text = result.text
        if result.tools_used:
            reply_text = f"{reply_text}\n\n---\n_使用ツール: {', '.join(result.tools_used)}_"

        await context.send_activity(reply_text)


def register_handlers(app: AgentApplication, handlers: FoundryAgent) -> None:
    # Routes are matched in registration order: the specific logout route must come before the catch-all.
    app.message(LOGOUT_PATTERN)(handlers.on_logout)
    app.activity(ActivityTypes.message, auth_handlers=[OAUTH_HANDLER])(handlers.on_message)


def create_agent_application(settings: Settings, config: Configuration | None = None):
    """Builds the Agents SDK components from environment variables (CONNECTIONS__*, AGENTAPPLICATION__*)."""
    config = config if config is not None else load_configuration_from_env(environ)

    storage = MemoryStorage()
    connection_manager = MsalConnectionManager(config=config)
    adapter = CloudAdapter(connection_manager=connection_manager)
    authorization = Authorization(storage, connection_manager, config=config)

    options = ApplicationOptions.from_config(config)
    options.storage = storage
    app = AgentApplication[TurnState](options, authorization=authorization)

    register_handlers(app, FoundryAgent(app, ApimFoundryClient(settings)))
    return app, adapter, config
