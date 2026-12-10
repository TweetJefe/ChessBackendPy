import base64
import hashlib
import hmac
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .database import Database
from .models import AccessKey, LoginCode, Playtest, User


class AccessError(ValueError):
    def __init__(self, code: str, status: int = 403):
        self.code, self.status = code, status
        super().__init__(code)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def normalize_code(value: str) -> str:
    value = value.strip().upper().replace("-", "").replace(" ", "")
    if re.fullmatch(r"(?:CG|CL)[A-Z2-7]{32}", value) is None:
        raise AccessError("invalid_code", 401)
    return value


@dataclass(frozen=True)
class Invitation:
    playtest: Playtest
    code: str | None = field(repr=False)
    is_used: bool = False
    number: int = 0
    username: str | None = None


@dataclass(frozen=True)
class Grant:
    subject: str
    playtest_id: str
    ends_at: int
    username: str | None = None


class AccessService:
    RETRY_SECONDS = 120
    LOGIN_SECONDS = 600

    def __init__(self, database: Database, key_secret: str, clock: Callable[[], float] = time.time):
        self.database, self.clock = database, clock
        self._secret = key_secret.encode("ascii")

    def _code(self, kind: str, identity: str) -> str:
        raw = hmac.digest(self._secret, f"{kind}:{identity}".encode("ascii"), "sha256")[:20]
        encoded = kind + base64.b32encode(raw).decode("ascii")
        return "-".join(encoded[i : i + 4] for i in range(0, len(encoded), 4))

    def create_playtest(self, slug, title, issue_starts_at, starts_at, ends_at, capacity=30):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", slug):
            raise ValueError("Playtest slug: 1–48 lowercase ASCII letters, digits, _ or -")
        if not 1 <= len(title.strip()) <= 120 or not title.isprintable():
            raise ValueError("Playtest title: 1–120 printable characters")
        if not issue_starts_at <= starts_at < ends_at:
            raise ValueError("Expected issue_starts_at <= starts_at < ends_at")
        if capacity is not None and (type(capacity) is not int or capacity <= 0):
            raise ValueError("Capacity must be positive or omitted")
        with self.database.write() as session:
            if session.get(Playtest, slug):
                raise ValueError("Playtest already exists; periods and capacity are immutable")
            session.add(
                Playtest(
                    slug=slug,
                    title=title.strip(),
                    issue_starts_at=issue_starts_at,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    capacity=capacity,
                )
            )

    def list_playtests(self):
        now = int(self.clock())
        with Session(self.database.engine) as session:
            return list(
                session.scalars(
                    select(Playtest)
                    .where(
                        Playtest.issue_starts_at <= now,
                        Playtest.ends_at > now,
                    )
                    .order_by(Playtest.starts_at, Playtest.slug)
                )
            )

    @staticmethod
    def _playtest(session, slug, now, *, activating=False):
        playtest = session.get(Playtest, slug)
        if playtest is None:
            raise AccessError("playtest_not_found", 404)
        if now >= playtest.ends_at:
            raise AccessError("playtest_ended")
        if now < (playtest.starts_at if activating else playtest.issue_starts_at):
            raise AccessError("playtest_not_started")
        return playtest

    def _user(self, session, telegram_user_id):
        user = session.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
        if user is None:
            # Стабильный ID делает резервирование ника повторяемым даже при потере SQLite commit.
            raw = hmac.digest(self._secret, f"player:{telegram_user_id}".encode(), "sha256")[:16]
            user = User(id=str(UUID(bytes=raw, version=4)), telegram_user_id=telegram_user_id)
            session.add(user)
            session.flush()
        return user

    @staticmethod
    def _key(session, slug, telegram_user_id):
        return session.scalar(
            select(AccessKey).where(
                AccessKey.playtest_id == slug,
                AccessKey.telegram_user_id == telegram_user_id,
            )
        )

    @staticmethod
    def _check_capacity(session, playtest):
        count = session.scalar(
            select(func.count())
            .select_from(AccessKey)
            .where(
                AccessKey.playtest_id == playtest.slug,
            )
        )
        if playtest.capacity is not None and count >= playtest.capacity:
            raise AccessError("capacity_reached", 409)

    def _issue(self, session, playtest, user, now):
        key = self._key(session, playtest.slug, user.telegram_user_id)
        if key is None:
            self._check_capacity(session, playtest)
            number = 1 + (
                session.scalar(
                    select(func.max(AccessKey.number)).where(
                        AccessKey.playtest_id == playtest.slug,
                    )
                )
                or 0
            )
            identity = str(uuid4())
            key = AccessKey(
                id=identity,
                playtest_id=playtest.slug,
                telegram_user_id=user.telegram_user_id,
                user_id=user.id,
                subject_id=user.id,
                number=number,
                key_hash=digest(normalize_code(self._code("CG", identity))),
                created_at=now,
                is_used=False,
            )
            session.add(key)
        return Invitation(
            playtest,
            None if key.is_used else self._code("CG", key.id),
            key.is_used,
            key.number,
            user.username,
        )

    def issue(self, slug: str, telegram_user_id: int) -> Invitation:
        if type(telegram_user_id) is not int or telegram_user_id <= 0:
            raise ValueError("Expected a real Telegram user ID")
        now = int(self.clock())
        with self.database.write() as session:
            playtest = self._playtest(session, slug, now)
            return self._issue(session, playtest, self._user(session, telegram_user_id), now)

    def enroll(self, slug, telegram_user_id, username, participants):
        if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
            raise AccessError("invalid_username", 422)
        username = username.lower()
        now = int(self.clock())
        with self.database.write() as session:
            playtest = self._playtest(session, slug, now)
            user = self._user(session, telegram_user_id)
            if user.username is not None and user.username != username:
                raise AccessError("username_locked", 409)
            owner = session.scalar(select(User).where(User.username == username))
            if owner is not None and owner.id != user.id:
                raise AccessError("username_unavailable", 409)
            if self._key(session, slug, telegram_user_id) is None:
                self._check_capacity(session, playtest)
            if participants is None:
                raise AccessError("platform_unavailable", 503)
            # Платформа резервирует ник в том же пространстве имён, что обычные аккаунты.
            participants.reserve(user.id, username)
            user.username = username
            self._issue(session, playtest, user, now)
        return self.state(slug, telegram_user_id)

    def state(self, slug, telegram_user_id):
        now = int(self.clock())
        with Session(self.database.engine) as session:
            playtest = session.get(Playtest, slug)
            if playtest is None:
                raise AccessError("playtest_not_found", 404)
            issued = session.scalar(
                select(func.count())
                .select_from(AccessKey)
                .where(
                    AccessKey.playtest_id == slug,
                )
            )
            user = session.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
            key = self._key(session, slug, telegram_user_id)
            phase = (
                "ended"
                if now >= playtest.ends_at
                else "upcoming"
                if now < playtest.issue_starts_at
                else "scheduled"
                if now < playtest.starts_at
                else "active"
            )
            invitation = None
            if key is not None:
                code = session.scalar(
                    select(LoginCode).where(
                        LoginCode.key_id == key.id,
                        LoginCode.is_used.is_(False),
                        LoginCode.expires_at > now,
                    )
                )
                invitation = {
                    "number": key.number,
                    "is_used": key.is_used,
                    "code": self._code("CG", key.id)
                    if not key.is_used and phase != "ended"
                    else None,
                    "login_code": self._code("CL", code.id) if code and phase == "active" else None,
                    "login_expires_at": code.expires_at if code and phase == "active" else None,
                }
            return {
                "wave": {
                    "id": slug,
                    "title": playtest.title,
                    "starts_at": playtest.starts_at,
                    "ends_at": playtest.ends_at,
                    "capacity": playtest.capacity,
                    "issued": issued,
                    "phase": phase,
                },
                "username": user.username if user else None,
                "invitation": invitation,
            }

    def login_code(self, slug: str, telegram_user_id: int) -> str:
        now = int(self.clock())
        with self.database.write() as session:
            self._playtest(session, slug, now, activating=True)
            key = session.scalar(
                select(AccessKey).where(
                    AccessKey.playtest_id == slug,
                    AccessKey.telegram_user_id == telegram_user_id,
                    AccessKey.is_used.is_(True),
                )
            )
            if key is None:
                raise AccessError("activation_required")
            code = session.scalar(select(LoginCode).where(LoginCode.key_id == key.id))
            if code is not None and not code.is_used and now < code.expires_at:
                return self._code("CL", code.id)
            if code is not None:
                session.delete(code)
                session.flush()
            identity = str(uuid4())
            raw = self._code("CL", identity)
            session.add(
                LoginCode(
                    id=identity,
                    key_id=key.id,
                    code_hash=digest(normalize_code(raw)),
                    created_at=now,
                    expires_at=now + self.LOGIN_SECONDS,
                    is_used=False,
                )
            )
            return raw

    def redeem(self, raw_code: str, attempt_secret: str) -> Grant:
        code = normalize_code(raw_code)
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", attempt_secret) is None:
            raise AccessError("invalid_request", 422)
        now, attempt = int(self.clock()), digest(attempt_secret)
        with self.database.write() as session:
            if code.startswith("CG"):
                record = key = session.scalar(
                    select(AccessKey).where(
                        AccessKey.key_hash == digest(code),
                    )
                )
            else:
                record = session.scalar(
                    select(LoginCode).where(LoginCode.code_hash == digest(code))
                )
                key = session.get(AccessKey, record.key_id) if record is not None else None
            if key is None:
                raise AccessError("invalid_code", 401)
            playtest = self._playtest(session, key.playtest_id, now, activating=True)
            if record.is_used:
                # Повтор того же запроса восстанавливает потерянный ответ, но не активирует заново.
                if (
                    record.attempt_hash != attempt
                    or record.retry_until is None
                    or now >= record.retry_until
                ):
                    raise AccessError("code_already_used", 409)
            else:
                if isinstance(record, LoginCode) and now >= record.expires_at:
                    raise AccessError("code_expired", 401)
                record.is_used = True
                record.attempt_hash = attempt
                record.retry_until = min(now + self.RETRY_SECONDS, playtest.ends_at)
                if isinstance(record, AccessKey):
                    record.used_at = now
            user = session.get(User, key.user_id)
            return Grant(key.subject_id, playtest.slug, playtest.ends_at, user.username)

    def statistics(self, slug):
        with Session(self.database.engine) as session:
            playtest = session.get(Playtest, slug)
            if playtest is None:
                raise AccessError("playtest_not_found", 404)
            rows = session.execute(
                select(AccessKey.is_used, func.count())
                .where(
                    AccessKey.playtest_id == slug,
                )
                .group_by(AccessKey.is_used)
            ).all()
            counts = dict(rows)
            return {
                "playtest": slug,
                "capacity": playtest.capacity,
                "issued": sum(counts.values()),
                "activated": counts.get(True, 0),
            }
