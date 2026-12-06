from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cg_backend.social.errors import SocialError
from cg_backend.social.friends.models import Friendship
from cg_backend.social.friends.pairs import involving, lock_pair, peer_id_column
from cg_backend.social.invitations.models import MatchInvite


async def has_active_invite(db: AsyncSession, pair: Friendship, now: datetime) -> bool:
    query = select(MatchInvite.id).join(Friendship, Friendship.id == MatchInvite.friendship_id)
    return (
        await db.scalar(
            query.where(
                involving(pair.first_id, pair.second_id),
                MatchInvite.state == "accepted",
                MatchInvite.expires_at > now,
                Friendship.id != pair.id,
            ).limit(1)
        )
        is not None
    )


async def lock_invite(
    db: AsyncSession, player: UUID, invitation_id: UUID
) -> tuple[Friendship, MatchInvite]:
    other = await db.scalar(
        select(peer_id_column(player))
        .join_from(Friendship, MatchInvite, MatchInvite.friendship_id == Friendship.id)
        .where(MatchInvite.id == invitation_id, involving(player))
    )
    if other is None:
        raise SocialError(404, "invite_not_found")
    pair = await lock_pair(db, player, other)
    invite = await db.get(MatchInvite, invitation_id)
    if (
        pair is None
        or pair.state != "accepted"
        or invite is None
        or invite.friendship_id != pair.id
    ):
        raise SocialError(404, "invite_not_found")
    return pair, invite
