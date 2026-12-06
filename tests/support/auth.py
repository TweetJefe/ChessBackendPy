from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

from cg_backend.auth.application import AuthServices
from cg_backend.auth.domain import AuthIdentity, InvalidToken, SessionInfo, TokenPair

PLAYER = UUID("00000000-0000-0000-0000-000000000001")
SESSION = UUID("00000000-0000-0000-0000-000000000002")
ACCESS = "private-access-token"
REFRESH = "r" * 43
KEY = "K" * 43
NOW = datetime(2026, 12, 1, tzinfo=UTC)
IDENTITY = AuthIdentity(PLAYER, "alice", SESSION)
PAIR = TokenPair(ACCESS, REFRESH, 900, NOW + timedelta(days=30), SESSION, PLAYER, "alice")


class FakeAuth:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.services = AuthServices(
            accounts=SimpleNamespace(register=self.register, login=self.login),
            recovery=SimpleNamespace(
                recover=self.recover, replace_recovery_key=self.replace_recovery_key
            ),
            tokens=SimpleNamespace(refresh=self.refresh),
            sessions=SimpleNamespace(
                logout=self.logout,
                logout_all=self.logout_all,
                list_sessions=self.list_sessions,
                revoke_session=self.revoke_session,
            ),
            identity=SimpleNamespace(authenticate=self.authenticate),
        )

    def record(self, *call):
        self.calls.append(call)
        if self.failure is not None:
            raise self.failure

    async def register(self, username, password, device_name=None):
        self.record("register", username, password, device_name)
        return replace(PAIR, recovery_key=KEY)

    async def recover(self, username, key, new_password):
        self.record("recover", username, key, new_password)
        return KEY

    async def replace_recovery_key(self, identity, current_password):
        self.record("replace_recovery_key", identity, current_password)
        return KEY

    async def login(self, username, password, device_name=None):
        self.record("login", username, password, device_name)
        return PAIR

    async def refresh(self, token):
        self.record("refresh", token)
        return PAIR

    async def logout(self, token):
        self.record("logout", token)

    async def authenticate(self, token):
        self.calls.append(("authenticate", token))
        if token != ACCESS:
            raise InvalidToken("private token failure")
        return IDENTITY

    async def list_sessions(self, identity):
        self.record("sessions", identity)
        return [SessionInfo(SESSION, NOW, NOW, NOW + timedelta(days=30), True)]

    async def revoke_session(self, identity, session_id):
        self.record("revoke", identity, session_id)

    async def logout_all(self, identity):
        self.record("logout_all", identity)
