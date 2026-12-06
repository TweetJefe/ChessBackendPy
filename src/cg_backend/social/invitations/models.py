from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cg_backend.database.base import Base


class MatchInvite(Base):
    __tablename__ = "match_invites"
    __table_args__ = (
        UniqueConstraint("friendship_id", name="uq_match_invite_friendship"),
        CheckConstraint("state IN ('pending', 'accepted', 'closed')", name="ck_match_invite_state"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    friendship_id: Mapped[UUID] = mapped_column(ForeignKey("friendships.id", ondelete="CASCADE"))
    sender_id: Mapped[UUID] = mapped_column(ForeignKey("auth_credentials.player_id"))
    state: Mapped[str] = mapped_column(String(10))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
