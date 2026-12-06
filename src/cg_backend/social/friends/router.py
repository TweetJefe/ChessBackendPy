from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from cg_backend.auth.domain import AuthIdentity
from cg_backend.social.friends.schemas import FriendName
from cg_backend.social.friends.service import FriendshipService


def create_friends_router(
    service: FriendshipService, identity: Callable[[Request], Awaitable[AuthIdentity]]
) -> APIRouter:
    router = APIRouter()
    account = Annotated[AuthIdentity, Depends(identity)]

    @router.post("/friend-requests", status_code=204)
    async def request_friend(player: account, body: FriendName):
        await service.request_friend(player, body.username)

    @router.post("/friend-requests/{request_id}/accept", status_code=204)
    async def accept_request(player: account, request_id: UUID):
        await service.decide_request(player, request_id, accept=True)

    @router.delete("/friend-requests/{request_id}", status_code=204)
    async def dismiss_request(player: account, request_id: UUID):
        await service.decide_request(player, request_id, accept=False)

    @router.delete("/friends/{player_id}", status_code=204)
    async def remove_friend(player: account, player_id: UUID):
        await service.remove_friend(player, player_id)

    return router
