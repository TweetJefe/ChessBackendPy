import hmac
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .config import Settings
from .database import Database
from .miniapp import install_miniapp
from .participants import PlatformParticipants
from .service import AccessError, AccessService, Grant


class RedeemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SecretStr = Field(min_length=34, max_length=80, repr=False)
    attempt_secret: SecretStr = Field(min_length=43, max_length=43, repr=False)


def create_app(service: AccessService, api_token: str, **miniapp) -> FastAPI:
    app = FastAPI(
        title="CursedGrid Playtest Access", docs_url=None, redoc_url=None, openapi_url=None
    )

    def authorize(request: Request):
        values = request.headers.getlist("authorization")
        expected = "Bearer " + api_token
        if (
            len(values) != 1
            or not values[0].isascii()
            or not hmac.compare_digest(values[0], expected)
        ):
            raise HTTPException(401, "Service authentication required")

    @app.middleware("http")
    async def no_store(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/playtest/assets/"):
            response.headers["Cache-Control"] = "public, max-age=86400"
        else:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://telegram.org; "
            "style-src 'self'; img-src 'self' data:; font-src 'self'; "
            "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse(status_code=422, content={"detail": "invalid_request"})

    @app.exception_handler(AccessError)
    async def access_error(_request, error):
        return JSONResponse(status_code=error.status, content={"detail": error.code})

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request, _error):
        return JSONResponse(status_code=503, content={"detail": "access_unavailable"})

    @app.get("/healthz")
    def health():
        with service.database.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ok"}

    @app.post("/v1/redeem", response_model=Grant, dependencies=[Depends(authorize)])
    def redeem(body: RedeemRequest, response: Response):
        return service.redeem(body.code.get_secret_value(), body.attempt_secret.get_secret_value())

    install_miniapp(app, service, **miniapp)
    return app


def application() -> FastAPI:
    settings = Settings.from_env()
    database = Database(settings.database_path)
    database.initialize()
    app = create_app(
        AccessService(database, settings.key_secret),
        settings.api_token,
        bot_token=settings.bot_token,
        participants=(
            PlatformParticipants(settings.platform_url, settings.api_token)
            if settings.platform_url
            else None
        ),
        default_wave=settings.default_wave,
        download_url=settings.download_url,
    )

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            database.close()

    app.router.lifespan_context = lifespan
    return app
