import logging
import secrets
from typing import Annotated, Optional

from fastapi import Body, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from .config import Settings, get_settings
from .obo_client import OboClient, OboExchangeError
from .token_validator import EntraTokenValidator, TokenValidationError

logger = logging.getLogger("auth_obo_module")


class OboRequest(BaseModel):
    user_token: str | None = None
    scopes: list[str] | None = None


class UserContext(BaseModel):
    oid: str
    tid: str
    caller_app_id: str
    upn: str | None = None
    name: str | None = None


class OboResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    user: UserContext


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def create_app(
    settings: Settings | None = None,
    validator: EntraTokenValidator | None = None,
    obo_client: OboClient | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Auth & OBO Module",
        version="0.1.0",
        description="Validates Teams user delegated tokens and performs Entra ID OBO exchange for Microsoft Foundry.",
    )

    def _get_settings() -> Settings:
        return settings or get_settings()

    def _get_validator(cfg: Annotated[Settings, Depends(_get_settings)]) -> EntraTokenValidator:
        if validator is not None:
            return validator
        if not hasattr(app.state, "validator"):
            app.state.validator = EntraTokenValidator(cfg)
        return app.state.validator

    def _get_obo_client(cfg: Annotated[Settings, Depends(_get_settings)]) -> OboClient:
        if obo_client is not None:
            return obo_client
        if not hasattr(app.state, "obo_client"):
            app.state.obo_client = OboClient(cfg)
        return app.state.obo_client

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/obo/token", response_model=OboResponse)
    async def exchange_obo_token(
        cfg: Annotated[Settings, Depends(_get_settings)],
        token_validator: Annotated[EntraTokenValidator, Depends(_get_validator)],
        client: Annotated[OboClient, Depends(_get_obo_client)],
        body: Optional[OboRequest] = Body(default=None),
        authorization: Annotated[Optional[str], Header()] = None,
        x_auth_module_key: Annotated[Optional[str], Header(alias="X-Auth-Module-Key")] = None,
    ) -> OboResponse:
        if cfg.apim_shared_secret:
            if not x_auth_module_key or not secrets.compare_digest(
                x_auth_module_key, cfg.apim_shared_secret
            ):
                raise HTTPException(status_code=401, detail="Invalid or missing X-Auth-Module-Key.")

        user_token = _extract_bearer(authorization) or (body.user_token if body else None)
        if not user_token:
            raise HTTPException(status_code=401, detail="Missing user bearer token.")

        try:
            claims = token_validator.validate(user_token)
        except TokenValidationError as exc:
            logger.warning("User token validation failed: %s", exc)
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        logger.info(
            "Validated user token oid=%s tid=%s caller_app_id=%s",
            claims.oid,
            claims.tid,
            claims.caller_app_id,
        )

        try:
            obo_result = await client.exchange(
                user_assertion=user_token,
                scopes=body.scopes if body and body.scopes else None,
            )
        except OboExchangeError as exc:
            logger.error("OBO exchange failed oid=%s error=%s", claims.oid, exc.error_code)
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        return OboResponse(
            access_token=obo_result.access_token,
            token_type=obo_result.token_type,
            expires_in=obo_result.expires_in,
            user=UserContext(
                oid=claims.oid,
                tid=claims.tid,
                caller_app_id=claims.caller_app_id,
                upn=claims.upn,
                name=claims.name,
            ),
        )

    return app


app = create_app()
