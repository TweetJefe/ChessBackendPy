from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from cg_backend.auth.domain import AuthIdentity
from cg_backend.social.friends.router import create_friends_router
from cg_backend.social.friends.service import FriendshipService
from cg_backend.social.invitations.router import create_invitations_router
from cg_backend.social.invitations.service import InvitationService
from cg_backend.social.presence.router import create_presence_router
from cg_backend.social.presence.service import PresenceService
from cg_backend.social.snapshot import SocialSnapshot, SocialSnapshotQuery


def create_social_router(
    friends: FriendshipService,
    presence: PresenceService,
    invitations: InvitationService,
    snapshots: SocialSnapshotQuery,
    identity: Callable[[Request], Awaitable[AuthIdentity]],
) -> APIRouter:
    router = APIRouter(prefix="/v1/social", tags=["Friends"])
    account = Annotated[AuthIdentity, Depends(identity)]

    @router.get("", response_model=SocialSnapshot)
    async def social(player: account, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return await snapshots.snapshot(player)

    router.include_router(create_presence_router(presence, identity))
    router.include_router(create_friends_router(friends, identity))
    router.include_router(create_invitations_router(invitations, identity))
    return router
