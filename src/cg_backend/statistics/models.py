from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from cg_backend.database.base import Base


class PlayerStats(Base):
    __tablename__ = "player_stats"
    __table_args__ = (
        CheckConstraint("matches = wins + losses + draws", name="ck_stats_total"),
        CheckConstraint("wins >= 0 AND losses >= 0 AND draws >= 0", name="ck_stats_nonnegative"),
    )
    player_id: Mapped[UUID] = mapped_column(ForeignKey("players.player_id"), primary_key=True)
    matches: Mapped[int] = mapped_column(BigInteger, server_default="0")
    wins: Mapped[int] = mapped_column(BigInteger, server_default="0")
    losses: Mapped[int] = mapped_column(BigInteger, server_default="0")
    draws: Mapped[int] = mapped_column(BigInteger, server_default="0")
