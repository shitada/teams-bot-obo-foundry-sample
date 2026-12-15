from __future__ import annotations

import logging
import sys
import traceback

from aiohttp import web
from botbuilder.core import TurnContext
from botbuilder.integration.aiohttp import (
    CloudAdapter,
    ConfigurationBotFrameworkAuthentication,
)

from .apim_client import ApimFoundryClient
from .bot import FoundrySsoBot
from .config import Settings, get_settings

logger = logging.getLogger("teams_bot_app")


class _DictConfig:
    """Adapter config object expected by ConfigurationBotFrameworkAuthentication."""

    def __init__(self, settings: Settings) -> None:
        self.APP_TYPE = settings.microsoft_app_type
        self.APP_ID = settings.microsoft_app_id
        self.APP_PASSWORD = settings.microsoft_app_password
        self.APP_TENANTID = settings.microsoft_app_tenant_id


def create_web_app(settings: Settings | None = None) -> web.Application:
    cfg = settings or get_settings()
    logging.basicConfig(level=getattr(logging, cfg.log_level.upper(), logging.INFO))

    adapter = CloudAdapter(ConfigurationBotFrameworkAuthentication(_DictConfig(cfg)))

    async def on_error(context: TurnContext, error: Exception) -> None:
        logger.error("Unhandled bot error: %s", error)
        traceback.print_exc(file=sys.stderr)
        await context.send_activity("Bot 処理中にエラーが発生しました。")

    adapter.on_turn_error = on_error

    apim_client = ApimFoundryClient(cfg)
    bot = FoundrySsoBot(cfg, apim_client)

    async def healthz(_req: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def messages(req: web.Request) -> web.Response:
        return await adapter.process(req, bot)

    app = web.Application()
    app.router.add_get("/healthz", healthz)
    app.router.add_post("/api/messages", messages)
    return app


def main() -> None:
    cfg = get_settings()
    app = create_web_app(cfg)
    web.run_app(app, host="0.0.0.0", port=cfg.port)


if __name__ == "__main__":
    main()
