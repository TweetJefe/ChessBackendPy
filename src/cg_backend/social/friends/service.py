from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import AuthIdentity, normalize_username
from cg_backend.auth.orm import AuthCredential
from cg_backend.social.errors import SocialError
from cg_backend.social.friends.models import Friendship
from cg_backend.social.friends.pairs import involving, lock_pair, peer_id_column

REQUEST_COOLDOWN = timedelta(seconds=30)


class FriendshipService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        clock: Callable[[], datetime] | None = None,
    ):
        self.sessions = sessions
        self.now = clock or (lambda: datetime.now(UTC))

    async def request_friend(self, identity: AuthIdentity, username: str) -> None:
        username = normalize_username(username)
        player = identity.player_id
        async with self.sessions() as db, db.begin():
            other = await db.scalar(
                select(AuthCredential.player_id).where(AuthCredential.username == username)
            )
            if other is None:
                raise SocialError(404, "player_not_found")
            pair = await lock_pair(db, player, other)
            now = self.now()
            if pair is not None:
                if pair.state == "accepted":
                    raise SocialError(409, "already_friends")
                if pair.state == "pending":
                    if pair.requested_by != player:
                        pair.state = "accepted"
                        pair.changed_at = now
                    return
                if pair.requested_by == player and now < pair.changed_at + REQUEST_COOLDOWN:
                    raise SocialError(429, "retry_later")
                # A stale UI action for a declined request must never decide its replacement.
                await db.delete(pair)
                await db.flush()
            first, second = sorted((player, other))
            db.add(
                Friendship(
                    id=uuid4(),
                    first_id=first,
                    second_id=second,
                    requested_by=player,
                    state="pending",
                    changed_at=now,
                )
            )

    async def decide_request(
        self, identity: AuthIdentity, request_id: UUID, *, accept: bool
    ) -> None:
        player = identity.player_id
        async with self.sessions() as db, db.begin():
            other = await db.scalar(
                select(peer_id_column(player)).where(Friendship.id == request_id, involving(player))
            )
            if other is None:
                raise SocialError(404, "request_not_found")
            pair = await lock_pair(db, player, other)
            if pair is None or pair.id != request_id or (accept and pair.requested_by == player):
                raise SocialError(404, "request_not_found")
            if accept and pair.state == "accepted":
                return
            if pair.state != "pending":
                raise SocialError(404, "request_not_found")
            pair.state = "accepted" if accept else "declined"
            pair.changed_at = self.now()

    async def remove_friend(self, identity: AuthIdentity, other: UUID) -> None:
        async with self.sessions() as db, db.begin():
            pair = await lock_pair(db, identity.player_id, other)
            if pair is None or pair.state != "accepted":
                raise SocialError(404, "friend_not_found")
            await db.delete(pair)  # Pending and accepted invitations are linked by a cascading FK.
