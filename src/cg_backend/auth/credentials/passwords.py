"""Bounded Argon2id password hashing and verification."""

import asyncio
from collections.abc import Callable
from typing import TypeVar

from pwdlib import PasswordHash

from cg_backend.auth.domain import validate_password

_T = TypeVar("_T")
# A valid Argon2id hash for an unrelated, discarded password. Missing usernames
# still perform the same expensive verification as an existing credential.
_DUMMY_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$"
    "vwfvphWKZvvATHCBzYc1dw$QYaQax6L3RaitsuP+SzXrTFvKnlfEpJ7XRKWcD932ys"
)


class PasswordService:
    def __init__(self, *, max_concurrency: int = 4) -> None:
        if type(max_concurrency) is not int or not 1 <= max_concurrency <= 4:
            raise ValueError("Password hashing concurrency must be between 1 and 4")
        self._passwords = PasswordHash.recommended()
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._workers: set[asyncio.Task] = set()

    async def _run(self, operation: Callable[..., _T], *args: object) -> _T:
        await self._semaphore.acquire()
        try:
            worker = asyncio.create_task(asyncio.to_thread(operation, *args))
        except BaseException:
            self._semaphore.release()
            raise
        self._workers.add(worker)

        def finished(task: asyncio.Task) -> None:
            self._workers.discard(task)
            self._semaphore.release()
            # Retrieve failures even if the request was cancelled while waiting.
            if not task.cancelled():
                task.exception()

        worker.add_done_callback(finished)
        # A cancelled request must not release capacity while its thread runs.
        return await asyncio.shield(worker)

    async def hash(self, password: str) -> str:
        validate_password(password)
        return await self._run(self._passwords.hash, password)

    async def verify(self, password: str, stored_hash: str | None) -> tuple[bool, str | None]:
        validate_password(password)
        matched, upgraded = await self._run(
            self._passwords.verify_and_update, password, stored_hash or _DUMMY_HASH
        )
        return (matched, upgraded) if stored_hash else (False, None)
