import hashlib
import re
import secrets

from cg_backend.auth.domain import InvalidRecoveryKey


def new_recovery_key() -> str:
    return secrets.token_urlsafe(32)


def recovery_digest(key: str) -> str:
    if not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9_-]{43}", key) is None:
        raise InvalidRecoveryKey("Invalid recovery credentials")
    return hashlib.sha256(b"cg-backend:recovery:v1\0" + key.encode("ascii")).hexdigest()
