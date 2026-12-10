"""Authentication values and validation independent of HTTP and persistence."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

AuthMethod = Literal["password", "playtest"]


class InvalidInput(ValueError):
    pass


class UsernameTaken(ValueError):
    pass


class InvalidCredentials(ValueError):
    pass


class InvalidRecoveryKey(ValueError):
    pass


class InvalidCurrentPassword(ValueError):
    pass


class InvalidToken(ValueError):
    pass


class SessionNotFound(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class AuthIdentity:
    player_id: UUID
    username: str
    session_id: UUID
    auth_method: AuthMethod = "password"
    session_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_in: int
    refresh_expires_at: datetime
    session_id: UUID
    player_id: UUID
    username: str
    token_type: str = "bearer"
    recovery_key: str | None = field(default=None, repr=False)
    auth_method: AuthMethod = "password"


@dataclass(frozen=True, slots=True)
class SessionInfo:
    session_id: UUID
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    current: bool
    device_name: str | None = None


def normalize_device_name(name: str | None) -> str | None:
    if name is None:
        return None
    if not isinstance(name, str) or not 1 <= len(name) <= 80 or not name.isprintable():
        raise InvalidInput("Device name must contain 1 to 80 printable characters")
    name = name.strip(" ")
    if not name:
        raise InvalidInput("Device name cannot be blank")
    return name


def normalize_username(username: str) -> str:
    if not isinstance(username, str) or re.fullmatch(r"[A-Za-z0-9_]{3,32}", username) is None:
        raise InvalidInput("Username must contain 3 to 32 ASCII letters, digits or underscores")
    return username.lower()


def validate_password(password: str) -> None:
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise InvalidInput("Password must contain 12 to 128 characters")
