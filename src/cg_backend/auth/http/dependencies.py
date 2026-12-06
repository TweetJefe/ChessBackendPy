import math
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

from fastapi import HTTPException, Request, Response

from cg_backend.auth.domain import AuthIdentity
from cg_backend.auth.sessions.identity import SessionAuthenticator

AUTH_HEADERS = {"WWW-Authenticate": "Bearer"}
IdentityDependency = Callable[[Request], Awaitable[AuthIdentity]]


class AuthThrottle:
    """Small per-process burst limit, keyed only by the actual transport peer."""

    def __init__(self) -> None:
        self.windows: OrderedDict[str, tuple[float, int]] = OrderedDict()

    async def check(self, request: Request) -> None:
        now = time.monotonic()
        client = request.client.host if request.client is not None else "unknown"
        started, count = self.windows.pop(client, (now, 0))
        if now - started >= 60:
            started, count = now, 0
        self.windows[client] = (started, count + 1)
        if len(self.windows) > 4_096:
            self.windows.popitem(last=False)
        if count >= 30:
            raise HTTPException(
                429,
                "Too many authentication attempts",
                headers={"Retry-After": str(max(1, math.ceil(60 - (now - started))))},
            )


def bearer_token(request: Request) -> str:
    values = request.headers.getlist("authorization")
    if len(values) == 1:
        value = values[0]
        parts = value.split(" ")
        if (
            len(value) <= 8_192
            and len(parts) == 2
            and parts[0].lower() == "bearer"
            and parts[1]
            and all(33 <= ord(character) <= 126 for character in parts[1])
        ):
            return parts[1]
    raise HTTPException(401, "Player authentication required", headers=AUTH_HEADERS)


def authentication_dependency(
    service: SessionAuthenticator,
) -> IdentityDependency:
    async def identity(request: Request) -> AuthIdentity:
        return await service.authenticate(bearer_token(request))

    return identity


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
