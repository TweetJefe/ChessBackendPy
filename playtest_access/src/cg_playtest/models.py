from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Playtest(Base):
    __tablename__ = "playtests"
    __table_args__ = (
        CheckConstraint("issue_starts_at <= starts_at AND starts_at < ends_at"),
        CheckConstraint("capacity IS NULL OR capacity > 0"),
    )
    slug: Mapped[str] = mapped_column(String(48), primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    issue_starts_at: Mapped[int] = mapped_column(Integer)
    starts_at: Mapped[int] = mapped_column(Integer)
    ends_at: Mapped[int] = mapped_column(Integer)
    capacity: Mapped[int | None] = mapped_column(Integer)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(Integer, unique=True)
    username: Mapped[str | None] = mapped_column(String(32), unique=True)


class AccessKey(Base):
    __tablename__ = "access_keys"
    __table_args__ = (
        UniqueConstraint("playtest_id", "telegram_user_id"),
        UniqueConstraint("playtest_id", "number", name="uq_invitation_number"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    playtest_id: Mapped[str] = mapped_column(ForeignKey("playtests.slug"))
    telegram_user_id: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    subject_id: Mapped[str] = mapped_column(String(36))
    number: Mapped[int] = mapped_column(Integer)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[int] = mapped_column(Integer)
    is_used: Mapped[bool] = mapped_column(Boolean, default=False)
    used_at: Mapped[int | None] = mapped_column(Integer)
    attempt_hash: Mapped[str | None] = mapped_column(String(64))
    retry_until: Mapped[int | None] = mapped_column(Integer)


class LoginCode(Base):
    __tablename__ = "login_codes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    key_id: Mapped[str] = mapped_column(ForeignKey("access_keys.id"), unique=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[int] = mapped_column(Integer)
    is_used: Mapped[bool] = mapped_column(Boolean, default=False)
    attempt_hash: Mapped[str | None] = mapped_column(String(64))
    retry_until: Mapped[int | None] = mapped_column(Integer)
