from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from cg_backend.database.base import Base


class Presence(Base):
    __tablename__ = "social_presence"
    __table_args__ = (CheckConstraint("status IN ('online', 'away')", name="ck_presence_status"),)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("auth_sessions.session_id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(6))
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
