"""Persistent credentials and revocable, rotating refresh sessions."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from cg_backend.database.base import Base


class AuthCredential(Base):
    __tablename__ = "auth_credentials"
    __table_args__ = (
        UniqueConstraint("username", name="uq_auth_username"),
        CheckConstraint("username ~ '^[a-z0-9_]{3,32}$'", name="ck_auth_username"),
        CheckConstraint("recovery_key_hash ~ '^[0-9a-f]{64}$'", name="ck_auth_recovery_hash"),
    )
    player_id: Mapped[UUID] = mapped_column(ForeignKey("players.player_id"), primary_key=True)
    username: Mapped[str] = mapped_column(String(32))
    password_hash: Mapped[str | None] = mapped_column(Text)
    recovery_key_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        Index("ix_auth_sessions_player_id", "player_id"),
        CheckConstraint("expires_at > created_at", name="ck_auth_session_expiry"),
        CheckConstraint(
            "last_used_at >= created_at AND last_used_at <= expires_at",
            name="ck_auth_session_last_used",
        ),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= created_at", name="ck_auth_session_revoked_at"
        ),
        CheckConstraint(
            "(revoked_at IS NULL) = (revocation_reason IS NULL)",
            name="ck_auth_session_revocation",
        ),
    )
    session_id: Mapped[UUID] = mapped_column(primary_key=True)
    player_id: Mapped[UUID] = mapped_column(ForeignKey("auth_credentials.player_id"))
    device_name: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocation_reason: Mapped[str | None] = mapped_column(String(32))


class RefreshToken(Base):
    __tablename__ = "auth_refresh_tokens"
    __table_args__ = (
        Index("ix_auth_refresh_tokens_session_id", "session_id"),
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="ck_auth_refresh_hash"),
        CheckConstraint("expires_at > created_at", name="ck_auth_refresh_expiry"),
        CheckConstraint(
            "consumed_at IS NULL OR consumed_at >= created_at", name="ck_auth_refresh_consumed_at"
        ),
    )
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("auth_sessions.session_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
