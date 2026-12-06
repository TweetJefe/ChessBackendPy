from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import AuthIdentity
from cg_backend.auth.orm import AuthCredential
from cg_backend.social.friends.models import Friendship
from cg_backend.social.friends.pairs import involving, peer, peer_id_column
from cg_backend.social.friends.schemas import Friend, FriendRequest
from cg_backend.social.invitations.models import MatchInvite
from cg_backend.social.invitations.schemas import Invitation
from cg_backend.social.presence.service import active_statuses


class SocialSnapshot(BaseModel):
    friends: list[Friend]
    friend_requests: list[FriendRequest]
    match_invites: list[Invitation]


class SocialSnapshotQuery:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        clock: Callable[[], datetime] | None = None,
    ):
        self.sessions = sessions
        self.now = clock or (lambda: datetime.now(UTC))

    async def snapshot(self, identity: AuthIdentity) -> SocialSnapshot:
        player = identity.player_id
        now = self.now()
        async with self.sessions() as db:
            rows = (
                await db.execute(
                    select(Friendship, AuthCredential.username, MatchInvite)
                    .join(AuthCredential, AuthCredential.player_id == peer_id_column(player))
                    .outerjoin(MatchInvite, MatchInvite.friendship_id == Friendship.id)
                    .where(involving(player), Friendship.state.in_(["pending", "accepted"]))
                    .order_by(AuthCredential.username)
                )
            ).all()
            friends = [peer(pair, player) for pair, _, _ in rows if pair.state == "accepted"]
            statuses = await active_statuses(db, friends, now)
        result = SocialSnapshot(friends=[], friend_requests=[], match_invites=[])
        for pair, username, invite in rows:
            other_id = peer(pair, player)
            if pair.state == "pending":
                result.friend_requests.append(
                    FriendRequest(
                        id=pair.id,
                        player_id=other_id,
                        username=username,
                        direction="outgoing" if pair.requested_by == player else "incoming",
                    )
                )
                continue
            result.friends.append(
                Friend(
                    player_id=other_id, username=username, status=statuses.get(other_id, "offline")
                )
            )
            if invite and invite.state != "closed" and invite.expires_at > now:
                result.match_invites.append(
                    Invitation(
                        id=invite.id,
                        player_id=other_id,
                        username=username,
                        status=invite.state,
                        expires_at=invite.expires_at,
                        direction="outgoing" if invite.sender_id == player else "incoming",
                    )
                )
        return result
