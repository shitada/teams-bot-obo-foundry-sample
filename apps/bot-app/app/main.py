from __future__ import annotations

import logging

from aiohttp import web
from microsoft_agents.hosting.aiohttp import jwt_authorization_middleware, start_agent_process

from .agent import create_agent_application
from .config import Settings, get_settings


@web.middleware
async def auth_middleware(request: web.Request, handler):
    # Health probes carry no Bot Service JWT; every other path must be authenticated.
    if request.path == "/healthz":
        return await handler(request)
    return await jwt_authorization_middleware(request, handler)


def create_web_app(settings: Settings | None = None) -> web.Application:
    cfg = settings or get_settings()
    level = getattr(logging, cfg.log_level.upper(), logging.INFO)
    logging.basicConfig(level=level)
    logging.getLogger("microsoft_agents").setLevel(level)

    agent_app, adapter, sdk_config = create_agent_application(cfg)

    async def healthz(_req: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def messages(req: web.Request) -> web.Response:
        return await start_agent_process(req, agent_app, adapter)

    app = web.Application(middlewares=[auth_middleware])
    # String key is required by jwt_authorization_middleware.
    app["agent_configuration"] = sdk_config
    app.router.add_get("/healthz", healthz)
    app.router.add_post("/api/messages", messages)
    return app


def main() -> None:
    cfg = get_settings()
    web.run_app(create_web_app(cfg), host="0.0.0.0", port=cfg.port)


if __name__ == "__main__":
    main()
