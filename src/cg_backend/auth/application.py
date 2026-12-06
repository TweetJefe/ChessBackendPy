"""Wire authentication use cases to a shared session factory and token issuer."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.credentials.service import AccountService
from cg_backend.auth.recovery.service import AccountRecovery
from cg_backend.auth.sessions.identity import SessionAuthenticator
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.auth.sessions.refresh import RefreshTokenService
from cg_backend.auth.sessions.service import SessionService
from cg_backend.auth.sessions.tokens import AccessTokens


@dataclass(frozen=True, slots=True)
class AuthServices:
    accounts: AccountService
    recovery: AccountRecovery
    tokens: RefreshTokenService
    sessions: SessionService
    identity: SessionAuthenticator


def build_auth_services(
    sessions: async_sessionmaker[AsyncSession],
    tokens: AccessTokens,
    passwords: PasswordService,
    refresh_ttl_seconds: int = 2_592_000,
) -> AuthServices:
    issuer = SessionIssuer(tokens, refresh_ttl_seconds)
    return AuthServices(
        accounts=AccountService(sessions, passwords, issuer),
        recovery=AccountRecovery(sessions, passwords),
        tokens=RefreshTokenService(sessions, issuer),
        sessions=SessionService(sessions),
        identity=SessionAuthenticator(sessions, tokens),
    )
