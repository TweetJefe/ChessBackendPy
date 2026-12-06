from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import AuthIdentity
from cg_backend.social.errors import SocialError
from cg_backend.social.friends.pairs import lock_pair, peer
from cg_backend.social.invitations.models import MatchInvite
from cg_backend.social.invitations.queries import has_active_invite, lock_invite

INVITE_COOLDOWN = timedelta(seconds=10)
INVITE_TTL = timedelta(seconds=120)
JOIN_WINDOW = timedelta(seconds=180)


class InvitationService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        clock: Callable[[], datetime] | None = None,
    ):
        self.sessions = sessions
        self.now = clock or (lambda: datetime.now(UTC))

    async def invite(self, identity: AuthIdentity, other: UUID) -> None:
        player = identity.player_id
        async with self.sessions() as db, db.begin():
            pair = await lock_pair(db, player, other)
            if pair is None or pair.state != "accepted":
                raise SocialError(409, "not_friends")
            current = await db.scalar(
                select(MatchInvite).where(MatchInvite.friendship_id == pair.id)
            )
            now = self.now()
            if current:
                if current.expires_at > now:
                    if current.state == "accepted":
                        raise SocialError(409, "player_busy")
                    if current.state == "closed":
                        raise SocialError(429, "retry_later")
                    if current.sender_id != player:
                        raise SocialError(409, "invite_pending")
                    return
                await db.delete(current)
                await db.flush()
            if await has_active_invite(db, pair, now):
                raise SocialError(409, "player_busy")
            db.add(
                MatchInvite(
                    id=uuid4(),
                    friendship_id=pair.id,
                    sender_id=player,
                    state="pending",
                    expires_at=now + INVITE_TTL,
                )
            )

    async def decide_invite(
        self, identity: AuthIdentity, invitation_id: UUID, *, accept: bool
    ) -> None:
        async with self.sessions() as db, db.begin():
            pair, invite = await lock_invite(db, identity.player_id, invitation_id)
            now = self.now()
            if accept and invite.sender_id == identity.player_id:
                raise SocialError(404, "invite_not_found")
            if invite.expires_at <= now or invite.state == "closed":
                raise SocialError(409, "invite_expired")
            if accept:
                if invite.state == "accepted":
                    return
                if await has_active_invite(db, pair, now):
                    raise SocialError(409, "player_busy")
                invite.state = "accepted"
                invite.expires_at = now + JOIN_WINDOW
            elif invite.state == "accepted":
                await db.delete(invite)
            else:
                invite.state = "closed"
                invite.expires_at = now + INVITE_COOLDOWN

    async def authorize_invite(
        self, account: AuthIdentity, invite_id: UUID
    ) -> tuple[UUID, UUID, datetime]:
        async with self.sessions() as db, db.begin():
            pair, invite = await lock_invite(db, account.player_id, invite_id)
            if invite.expires_at <= self.now():
                raise SocialError(409, "invite_expired")
            if invite.state != "accepted":
                raise SocialError(409, "invite_not_accepted")
            return invite.sender_id, peer(pair, invite.sender_id), invite.expires_at
