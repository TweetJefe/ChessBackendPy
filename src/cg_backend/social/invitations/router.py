from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from cg_backend.auth.domain import AuthIdentity
from cg_backend.social.invitations.schemas import FriendTarget
from cg_backend.social.invitations.service import InvitationService


def create_invitations_router(
    service: InvitationService, identity: Callable[[Request], Awaitable[AuthIdentity]]
) -> APIRouter:
    router = APIRouter()
    account = Annotated[AuthIdentity, Depends(identity)]

    @router.post("/match-invites", status_code=204)
    async def invite(player: account, body: FriendTarget):
        await service.invite(player, body.player_id)

    @router.post("/match-invites/{invite_id}/accept", status_code=204)
    async def accept_invite(player: account, invite_id: UUID):
        await service.decide_invite(player, invite_id, accept=True)

    @router.delete("/match-invites/{invite_id}", status_code=204)
    async def dismiss_invite(player: account, invite_id: UUID):
        await service.decide_invite(player, invite_id, accept=False)

    return router
