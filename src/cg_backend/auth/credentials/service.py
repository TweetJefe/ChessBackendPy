"""Create accounts and verify credentials for new sign-ins."""

from dataclasses import replace
from uuid import uuid4

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.domain import (
    InvalidCredentials,
    InvalidInput,
    TokenPair,
    UsernameTaken,
    normalize_device_name,
    normalize_username,
    validate_password,
)
from cg_backend.auth.orm import AuthCredential
from cg_backend.auth.recovery.keys import new_recovery_key, recovery_digest
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.players.models import Player


class AccountService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        passwords: PasswordService,
        issuer: SessionIssuer,
    ) -> None:
        self.sessions = sessions
        self.passwords = passwords
        self.issuer = issuer

    async def register(
        self, username: str, password: str, device_name: str | None = None
    ) -> TokenPair:
        username = normalize_username(username)
        device_name = normalize_device_name(device_name)
        validate_password(password)
        password_hash = await self.passwords.hash(password)
        key = new_recovery_key()
        try:
            async with self.sessions() as session, session.begin():
                player_id = uuid4()
                await session.execute(insert(Player).values(player_id=player_id))
                credential = AuthCredential(
                    player_id=player_id,
                    username=username,
                    password_hash=password_hash,
                    recovery_key_hash=recovery_digest(key),
                )
                session.add(credential)
                await session.flush()
                pair = await self.issuer.issue(session, credential, device_name)
        except IntegrityError as error:
            constraint = getattr(getattr(error.orig, "__cause__", None), "constraint_name", None)
            if (getattr(error.orig, "sqlstate", None), constraint) == ("23505", "uq_auth_username"):
                raise UsernameTaken("Username is already registered") from None
            raise
        return replace(pair, recovery_key=key)

    async def login(
        self, username: str, password: str, device_name: str | None = None
    ) -> TokenPair:
        device_name = normalize_device_name(device_name)
        try:
            username = normalize_username(username)
            validate_password(password)
        except InvalidInput:
            raise InvalidCredentials("Invalid username or password") from None
        async with self.sessions() as session:
            credential = await session.scalar(
                select(AuthCredential).where(AuthCredential.username == username)
            )
            stored_hash = credential.password_hash if credential else None
        valid, replacement = await self.passwords.verify(password, stored_hash)
        if not valid or credential is None:
            raise InvalidCredentials("Invalid username or password")
        async with self.sessions() as session, session.begin():
            # Login and global revocation serialize on the same account row.
            current = await session.scalar(
                select(AuthCredential)
                .where(AuthCredential.player_id == credential.player_id)
                .with_for_update()
            )
            if current is None:
                raise InvalidCredentials("Invalid username or password")
            if current.password_hash != stored_hash:
                valid, replacement = await self.passwords.verify(password, current.password_hash)
                if not valid:
                    raise InvalidCredentials("Invalid username or password")
            if replacement is not None:
                current.password_hash = replacement
            pair = await self.issuer.issue(session, current, device_name)
        return pair
