"""Reset a password or replace a recovery key under the account lock."""

import hmac

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.domain import (
    AuthIdentity,
    InvalidCurrentPassword,
    InvalidRecoveryKey,
    InvalidToken,
    normalize_username,
    validate_password,
)
from cg_backend.auth.orm import AuthCredential
from cg_backend.auth.recovery.keys import new_recovery_key, recovery_digest
from cg_backend.auth.sessions.store import require_active_identity, revoke_account_sessions


class AccountRecovery:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], passwords: PasswordService
    ) -> None:
        self.sessions = sessions
        self.passwords = passwords

    @staticmethod
    def _check_recovery_digest(supplied: str, stored: str | None) -> None:
        if not hmac.compare_digest(supplied, stored or "0" * 64) or stored is None:
            raise InvalidRecoveryKey("Invalid recovery credentials")

    async def recover(self, username: str, recovery_key: str, new_password: str) -> str:
        username = normalize_username(username)
        validate_password(new_password)
        digest = recovery_digest(recovery_key)
        async with self.sessions() as session:
            stored = await session.scalar(
                select(AuthCredential.recovery_key_hash).where(AuthCredential.username == username)
            )
        self._check_recovery_digest(digest, stored)
        password_hash = await self.passwords.hash(new_password)
        async with self.sessions() as session, session.begin():
            credential = await session.scalar(
                select(AuthCredential).where(AuthCredential.username == username).with_for_update()
            )
            # The key might already have been used or replaced while hashing the password.
            self._check_recovery_digest(
                digest, credential.recovery_key_hash if credential else None
            )
            key = new_recovery_key()
            credential.recovery_key_hash = recovery_digest(key)
            credential.password_hash = password_hash
            await revoke_account_sessions(session, credential.player_id, "PASSWORD_RESET")
        return key

    async def replace_recovery_key(self, identity: AuthIdentity, current_password: str) -> str:
        async with self.sessions() as session:
            stored_hash = await session.scalar(
                select(AuthCredential.password_hash).where(
                    AuthCredential.player_id == identity.player_id
                )
            )
        valid, replacement = await self.passwords.verify(current_password, stored_hash)
        if not valid:
            raise InvalidCurrentPassword("Invalid current password")
        async with self.sessions() as session, session.begin():
            credential = await session.scalar(
                select(AuthCredential)
                .where(AuthCredential.player_id == identity.player_id)
                .with_for_update()
            )
            await require_active_identity(session, identity, lock=True)
            if credential is None:
                raise InvalidToken("Invalid session")
            if credential.password_hash != stored_hash:
                valid, replacement = await self.passwords.verify(
                    current_password, credential.password_hash
                )
                if not valid:
                    raise InvalidCurrentPassword("Invalid current password")
            if replacement is not None:
                credential.password_hash = replacement
            key = new_recovery_key()
            credential.recovery_key_hash = recovery_digest(key)
        return key
