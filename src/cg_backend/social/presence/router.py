from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from cg_backend.auth.domain import AuthIdentity
from cg_backend.social.presence.schemas import Heartbeat
from cg_backend.social.presence.service import PresenceService


def create_presence_router(
    service: PresenceService, identity: Callable[[Request], Awaitable[AuthIdentity]]
) -> APIRouter:
    router = APIRouter()
    account = Annotated[AuthIdentity, Depends(identity)]

    @router.put("/presence", status_code=204)
    async def presence(player: account, body: Heartbeat):
        await service.heartbeat(player, body.status)

    return router
