from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from cg_backend.database.base import Base


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (
        CheckConstraint("finished_at >= started_at", name="ck_match_times"),
        CheckConstraint("winner IS NULL OR winner IN ('WHITE', 'BLACK')", name="ck_match_winner"),
        CheckConstraint("mode = 'MOBA'", name="ck_match_mode"),
        CheckConstraint("schema_version = 1", name="ck_match_schema"),
    )
    match_id: Mapped[UUID] = mapped_column(primary_key=True)
    mode: Mapped[str] = mapped_column(String(32))
    schema_version: Mapped[int] = mapped_column(Integer)
    winner: Mapped[str | None] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rules_version: Mapped[str] = mapped_column(String(128))
    catalog_version: Mapped[str] = mapped_column(String(128))
    balance_version: Mapped[str] = mapped_column(String(128))
    # Full normalized immutable fact, including clock settings and explicit draft availability.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fingerprint: Mapped[str] = mapped_column(String(64))
    stored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MatchPlayer(Base):
    __tablename__ = "match_players"
    __table_args__ = (
        UniqueConstraint("match_id", "player_id", name="uq_match_player"),
        CheckConstraint("side IN ('WHITE', 'BLACK')", name="ck_player_side"),
        CheckConstraint("outcome IN ('WIN', 'LOSS', 'DRAW')", name="ck_player_outcome"),
        Index("ix_match_players_player_match", "player_id", "match_id"),
    )
    match_id: Mapped[UUID] = mapped_column(ForeignKey("matches.match_id"), primary_key=True)
    side: Mapped[str] = mapped_column(String(16), primary_key=True)
    player_id: Mapped[UUID] = mapped_column(ForeignKey("players.player_id"))
    outcome: Mapped[str] = mapped_column(String(16))


class DraftAction(Base):
    __tablename__ = "draft_actions"
    __table_args__ = (
        UniqueConstraint("match_id", "hero_id", name="uq_draft_hero"),
        CheckConstraint("action_index >= 0 AND elapsed_ns >= 0", name="ck_draft_nonnegative"),
        CheckConstraint("side IN ('WHITE', 'BLACK')", name="ck_draft_side"),
        CheckConstraint("kind IN ('BAN', 'PICK')", name="ck_draft_kind"),
    )
    match_id: Mapped[UUID] = mapped_column(ForeignKey("matches.match_id"), primary_key=True)
    action_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    side: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    hero_id: Mapped[str] = mapped_column(String(128))
    automatic: Mapped[bool]
    elapsed_ns: Mapped[int] = mapped_column(BigInteger)


class DraftPlacement(Base):
    __tablename__ = "draft_placements"
    __table_args__ = (
        UniqueConstraint("match_id", "x", "y", name="uq_placement_square"),
        CheckConstraint("side IN ('WHITE', 'BLACK')", name="ck_placement_side"),
        CheckConstraint("x BETWEEN 0 AND 7 AND y BETWEEN 0 AND 7", name="ck_placement_board"),
    )
    match_id: Mapped[UUID] = mapped_column(ForeignKey("matches.match_id"), primary_key=True)
    hero_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    side: Mapped[str] = mapped_column(String(16))
    x: Mapped[int] = mapped_column(Integer)
    y: Mapped[int] = mapped_column(Integer)
