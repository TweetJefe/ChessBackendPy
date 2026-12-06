from uuid import UUID

from sqlalchemy import ColumnElement, case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cg_backend.auth.orm import AuthCredential
from cg_backend.social.errors import SocialError
from cg_backend.social.friends.models import Friendship


def involving(*players: UUID):
    return or_(Friendship.first_id.in_(players), Friendship.second_id.in_(players))


def peer_id_column(player: UUID) -> ColumnElement[UUID]:
    return case((Friendship.first_id == player, Friendship.second_id), else_=Friendship.first_id)


def peer(pair: Friendship, player_id: UUID) -> UUID:
    return pair.second_id if pair.first_id == player_id else pair.first_id


async def lock_pair(db: AsyncSession, player: UUID, other: UUID) -> Friendship | None:
    """Lock both account rows in UUID order, including for a new friendship."""
    if player == other:
        raise SocialError(409, "self_not_allowed")
    first, second = sorted((player, other))
    locked = (
        await db.scalars(
            select(AuthCredential.player_id)
            .where(AuthCredential.player_id.in_([first, second]))
            .order_by(AuthCredential.player_id)
            .with_for_update()
        )
    ).all()
    if len(locked) != 2:
        raise SocialError(404, "player_not_found")
    return await db.scalar(
        select(Friendship).where(Friendship.first_id == first, Friendship.second_id == second)
    )
