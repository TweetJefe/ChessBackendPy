from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from cg_backend.database.base import Base


class PlaytestAccount(Base):
    __tablename__ = "playtest_accounts"
    player_id: Mapped[UUID] = mapped_column(
        ForeignKey("auth_credentials.player_id"), primary_key=True
    )
    playtest_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
