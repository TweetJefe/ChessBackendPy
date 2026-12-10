from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as SQLTimeoutError

from cg_backend.auth.domain import (
    InvalidCredentials,
    InvalidCurrentPassword,
    InvalidInput,
    InvalidRecoveryKey,
    InvalidToken,
    SessionNotFound,
    UsernameTaken,
)
from cg_backend.auth.http import AUTH_HEADERS
from cg_backend.database.errors import transient_database_error
from cg_backend.playtests.client import PlaytestError
from cg_backend.social.errors import SocialError


def error_response(status: int, detail: str, headers: dict[str, str] | None = None):
    async def respond(_request, _error):
        return JSONResponse(status_code=status, content={"detail": detail}, headers=headers)

    return respond


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(PlaytestError)
    async def playtest_error(_request, error: PlaytestError):
        return JSONResponse(
            status_code=error.status,
            content={"detail": error.code},
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _error):
        # FastAPI's default errors include request input, including passwords and refresh tokens.
        return JSONResponse(status_code=422, content={"detail": "Invalid request"})

    for error_type, status, detail in (
        (UsernameTaken, 409, "Username unavailable"),
        (SessionNotFound, 404, "Session not found"),
        (InvalidInput, 422, "Invalid request"),
        (InvalidRecoveryKey, 401, "Invalid recovery credentials"),
        (InvalidCurrentPassword, 403, "Invalid current password"),
    ):
        app.add_exception_handler(error_type, error_response(status, detail))
    app.add_exception_handler(
        InvalidCredentials, error_response(401, "Invalid username or password", AUTH_HEADERS)
    )
    app.add_exception_handler(
        InvalidToken, error_response(401, "Invalid or expired credentials", AUTH_HEADERS)
    )

    @app.exception_handler(SocialError)
    async def social_error(_request, error: SocialError):
        return JSONResponse(status_code=error.status, content={"detail": error.code})

    @app.exception_handler(DBAPIError)
    async def database_error(_request, error: DBAPIError):
        if transient_database_error(error):
            return JSONResponse(
                status_code=503, content={"detail": "Database temporarily unavailable"}
            )
        return JSONResponse(status_code=500, content={"detail": "Could not read history"})

    @app.exception_handler(SQLTimeoutError)
    async def database_timeout(_request, _error):
        return JSONResponse(status_code=503, content={"detail": "Database temporarily unavailable"})
