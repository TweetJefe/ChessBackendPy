from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cg_backend.database.base import Base


class Friendship(Base):
    __tablename__ = "friendships"
    __table_args__ = (
        UniqueConstraint("first_id", "second_id", name="uq_friendship_pair"),
        CheckConstraint("first_id < second_id", name="ck_friendship_order"),
        CheckConstraint("requested_by IN (first_id, second_id)", name="ck_friendship_requester"),
        CheckConstraint("state IN ('pending', 'accepted', 'declined')", name="ck_friendship_state"),
        Index("ix_friendships_second", "second_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    first_id: Mapped[UUID] = mapped_column(ForeignKey("auth_credentials.player_id"))
    second_id: Mapped[UUID] = mapped_column(ForeignKey("auth_credentials.player_id"))
    requested_by: Mapped[UUID]
    state: Mapped[str] = mapped_column(String(10))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
