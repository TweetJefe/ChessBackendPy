"""Game admission credentials remain separate from account/service credentials."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cg_backend.auth.domain import AuthIdentity, InvalidToken
from cg_backend.auth.sessions.tokens import AccessTokens
from cg_backend.config import Settings, env_secret
from cg_backend.game_access.configuration import optional_game_ticket_service
from cg_backend.game_access.router import TicketResponse
from cg_backend.game_access.tickets.issuer import GameTicketService
from cg_backend.game_access.tickets.models import InvitedPlayer, NamedPlayer
from cg_backend.game_access.tickets.verifier import GameTicketVerifier
from cg_backend.http.app import create_app
from tests.support.auth import FakeAuth
from tests.support.http import account_settings, ready

PLAYER, SESSION = uuid4(), uuid4()
IDENTITY = AuthIdentity(PLAYER, "alice", SESSION)
SERVICE_TOKEN = "service-" + "s" * 32
JWT_SECRET = "account-" + "a" * 32
AUDIENCE = "mobachess-local"
TARGET = "wss://localhost:8443/ws"
NOW = 1_800_000_000


def settings(**overrides):
    return account_settings(**{"auth_jwt_secret": JWT_SECRET, **overrides})


@pytest.fixture
def keys():
    private = Ed25519PrivateKey.generate()
    return (
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ),
    )


def service(keys, **overrides):
    return GameTicketService(keys[0], audience=AUDIENCE, server_url=TARGET, **overrides)


def test_ticket_cannot_outlive_the_authenticated_session(keys):
    deadline = datetime.fromtimestamp(NOW + 5, UTC)
    identity = replace(IDENTITY, auth_method="playtest", session_expires_at=deadline)
    ticket = service(keys, clock=lambda: NOW).issue(identity)
    assert ticket.expires_at == deadline
    with pytest.raises(InvalidToken):
        service(keys, clock=lambda: NOW + 5).issue(identity)


def verifier(keys, **overrides):
    return GameTicketVerifier(
        keys[1], audience=AUDIENCE, principal_factory=lambda player: player, **overrides
    )


def claims():
    return {
        "iss": "cg-backend",
        "aud": AUDIENCE,
        "purpose": "game_ticket",
        "mode": "MOBA",
        "sub": str(PLAYER),
        "sid": str(SESSION),
        "jti": str(uuid4()),
        "iat": NOW,
        "nbf": NOW,
        "exp": NOW + 45,
    }


def signed(keys, payload):
    return jwt.encode(payload, keys[0], algorithm="EdDSA")


def test_signed_account_name_reaches_game_principal(keys):
    ticket = service(keys, clock=lambda: NOW).issue(IDENTITY)
    admission = GameTicketVerifier(keys[1], audience=AUDIENCE, clock=lambda: NOW)
    assert admission.verify(ticket.ticket) == NamedPlayer(str(PLAYER), IDENTITY.username)


@pytest.mark.parametrize("username", ["", "a" * 33, "<admin>", 42, "alice\n"])
def test_invalid_signed_account_names_are_rejected(keys, username):
    assert verifier(keys, clock=lambda: NOW).verify(
        signed(keys, {**claims(), "username": username})
    ) is None


def test_issued_ticket_is_short_lived_scoped_and_verifies_without_network(keys, monkeypatch):
    def network_must_not_run(*args, **kwargs):
        pytest.fail("Offline ticket verification must not perform network I/O")

    monkeypatch.setattr("socket.socket", network_must_not_run)
    clock = [NOW]
    issuer = service(keys, clock=lambda: clock[0])
    issued = issuer.issue(IDENTITY)
    admission = verifier(keys, clock=lambda: clock[0])
    assert issued.player_id == PLAYER
    assert issued.server_url == TARGET
    assert issued.expires_at == datetime.fromtimestamp(NOW + 45, UTC)
    assert issued.ticket not in repr(issued)
    assert issued.ticket not in repr(TicketResponse.model_validate(issued))
    assert jwt.get_unverified_header(issued.ticket)["alg"] == "EdDSA"
    decoded = jwt.decode(issued.ticket, options={"verify_signature": False})
    assert decoded["sub"] == str(PLAYER) and decoded["sid"] == str(SESSION)
    assert decoded["iss"] == "cg-backend" and decoded["aud"] == AUDIENCE
    assert decoded["purpose"] == "game_ticket" and decoded["mode"] == "MOBA"
    assert decoded["iat"] == decoded["nbf"] == NOW
    assert decoded["exp"] - decoded["iat"] == 45
    UUID(decoded["jti"])
    assert admission.verify(issued.ticket) == str(PLAYER)
    # Reuse within the explicit short lifetime is supported; there is no fake replay cache.
    assert admission.verify(issued.ticket) == str(PLAYER)
    clock[0] = NOW + 44.999
    assert admission.verify(issued.ticket) == str(PLAYER)
    clock[0] = NOW + 45
    assert admission.verify(issued.ticket) is None
    assert (
        jwt.decode(issuer.issue(IDENTITY).ticket, options={"verify_signature": False})["jti"]
        != decoded["jti"]
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"iss": "other"},
        {"aud": "different-server"},
        {"aud": [AUDIENCE]},
        {"purpose": "access"},
        {"mode": "ORDINARY"},
        {"sub": "alice"},
        {"sid": 42},
        {"jti": "not-uuid"},
        {"sub": PLAYER.hex},
        {"sid": None},
        {"iat": True},
        {"iat": str(NOW)},
        {"iat": float(NOW)},
        {"exp": float(NOW + 45)},
        {"nbf": False},
        {"iat": NOW + 1, "nbf": NOW + 1},
        {"nbf": NOW - 1},
        {"exp": NOW},
        {"exp": NOW - 1},
        {"exp": NOW + 121},
        {"iat": -1, "nbf": -1},
    ],
)
def test_signed_but_invalid_claims_are_rejected(keys, patch):
    assert verifier(keys, clock=lambda: NOW).verify(signed(keys, {**claims(), **patch})) is None


@pytest.mark.parametrize("missing", list(claims()))
def test_every_security_claim_is_required(keys, missing):
    payload = claims()
    del payload[missing]
    assert verifier(keys, clock=lambda: NOW).verify(signed(keys, payload)) is None


def test_wrong_key_unsigned_and_hmac_or_account_tokens_are_rejected(keys):
    admission = verifier(keys, clock=lambda: NOW)
    wrong_key = Ed25519PrivateKey.generate()
    assert admission.verify(jwt.encode(claims(), wrong_key, algorithm="EdDSA")) is None
    assert admission.verify(jwt.encode(claims(), "", algorithm="none")) is None
    assert admission.verify(jwt.encode(claims(), JWT_SECRET, algorithm="HS256")) is None
    access = AccessTokens(JWT_SECRET).issue(PLAYER, SESSION, datetime.now(UTC))
    for token in (access, SERVICE_TOKEN, "r" * 43, "alice-local", "", "x" * 8193, None):
        assert admission.verify(token) is None
    token = signed(keys, claims())
    head, payload, signature = token.split(".")
    tampered_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    assert admission.verify(f"{head}.{payload}.{tampered_signature}") is None


def test_lifetime_limit_and_separate_public_key_are_enforced(keys):
    assert (
        verifier(keys, clock=lambda: NOW, max_ttl_seconds=45).verify(
            signed(keys, {**claims(), "exp": NOW + 46})
        )
        is None
    )
    assert verifier(keys, clock=lambda: NOW).verify(
        signed(keys, {**claims(), "exp": NOW + 120})
    ) == str(PLAYER)
    with pytest.raises(ValueError):
        GameTicketVerifier(keys[0], audience=AUDIENCE)
    with pytest.raises(ValueError):
        GameTicketService(keys[1], audience=AUDIENCE, server_url=TARGET)
    for ttl in (0, 121, True, 45.0):
        with pytest.raises(ValueError):
            service(keys, ttl_seconds=ttl)
        with pytest.raises(ValueError):
            verifier(keys, max_ttl_seconds=ttl)


class SessionAuth:
    def __init__(self):
        self.tokens = AccessTokens(JWT_SECRET)
        self.revoked = False
        self.calls = 0

    async def authenticate(self, token):
        self.calls += 1
        account = self.tokens.decode(token)
        if self.revoked:
            raise InvalidToken("Session revoked")
        return AuthIdentity(account.player_id, "alice", account.session_id)


def game_app(auth, issuer=None, invitations=None):
    return create_app(
        history=object(),
        statistics=object(),
        settings=settings(),
        readiness=ready,
        auth=replace(FakeAuth().services, identity=auth),
        game_ticket_service=issuer,
        invitations=invitations,
    )


@pytest.fixture
async def api(keys):
    auth = SessionAuth()
    app = game_app(auth, service(keys))
    access = auth.tokens.issue(PLAYER, SESSION, datetime.now(UTC))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, auth, access


async def test_ticket_endpoint_uses_verified_identity_and_is_not_cacheable(api, keys):
    client, auth, access = api
    response = await client.post(
        "/v1/game-access/ticket",
        json={"mode": "MOBA"},
        headers={"Authorization": f"Bearer {access}"},
    )
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Pragma"] == "no-cache"
    body = response.json()
    assert set(body) == {"ticket", "expires_at", "server_url", "player_id"}
    assert body["player_id"] == str(PLAYER) and body["server_url"] == TARGET
    assert verifier(keys).verify(body["ticket"]) == str(PLAYER)
    assert auth.calls == 1
    # No body also selects the configured MOBA destination.
    assert (
        await client.post("/v1/game-access/ticket", headers={"Authorization": f"Bearer {access}"})
    ).status_code == 200


async def test_sandbox_ticket_uses_account_identity_and_disjoint_mode(api, keys):
    client, auth, access = api
    response = await client.post(
        "/v1/game-access/sandbox/ticket",
        json={},
        headers={"Authorization": f"Bearer {access}"},
    )
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Pragma"] == "no-cache"
    body = response.json()
    assert body["player_id"] == str(PLAYER)
    assert body["server_url"] == TARGET + "/sandbox"
    assert verifier(keys, mode="SANDBOX").verify(body["ticket"]) == str(PLAYER)
    assert verifier(keys).verify(body["ticket"]) is None
    normal = service(keys).issue(IDENTITY).ticket
    assert verifier(keys, mode="SANDBOX").verify(normal) is None
    assert auth.calls == 1


async def test_sandbox_ticket_requires_active_account_and_forbids_overrides(api):
    client, auth, access = api
    path = "/v1/game-access/sandbox/ticket"
    for token in (None, SERVICE_TOKEN, "alice-local", "invalid"):
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        assert (await client.post(path, headers=headers)).status_code == 401
    headers = {"Authorization": f"Bearer {access}"}
    for body in ({"player_id": str(uuid4())}, {"server_url": "wss://other/ws"}, {"mode": "MOBA"}):
        assert (await client.post(path, headers=headers, json=body)).status_code == 422
    auth.revoked = True
    assert (await client.post(path, headers=headers, json={})).status_code == 401


def test_sandbox_ticket_cannot_contain_match_invitation(keys):
    with pytest.raises(ValueError, match="invitation"):
        service(keys).issue(IDENTITY, mode="SANDBOX", invite_id=uuid4())
    private = {"invite_id": str(uuid4()), "peer_id": str(uuid4()), "join_until": NOW + 100}
    token = signed(keys, {**claims(), **private, "mode": "SANDBOX"})
    assert verifier(keys, clock=lambda: NOW, mode="SANDBOX").verify(token) is None


async def test_ticket_endpoint_rejects_wrong_credentials_and_revoked_sessions(api, keys):
    client, auth, access = api
    game_ticket = service(keys).issue(IDENTITY).ticket
    for token in (None, SERVICE_TOKEN, "r" * 43, "alice-local", game_ticket):
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        reply = await client.post("/v1/game-access/ticket", headers=headers)
        assert reply.status_code == 401
        assert reply.headers["WWW-Authenticate"] == "Bearer"
    auth.revoked = True
    assert (
        await client.post("/v1/game-access/ticket", headers={"Authorization": f"Bearer {access}"})
    ).status_code == 401
    # Offline game ticket validity remains bounded by expiry after backend logout.
    assert verifier(keys).verify(game_ticket) == str(PLAYER)


async def test_invite_ticket_contains_only_the_server_authorized_pair(keys):
    peer, invite = uuid4(), uuid4()
    until = datetime.now(UTC) + timedelta(seconds=180)

    class Accepted:
        async def authorize_invite(self, account, invite_id):
            assert account == IDENTITY
            assert invite_id == invite
            return peer, PLAYER, until

    auth = SessionAuth()
    app = game_app(auth, service(keys), Accepted())
    access = auth.tokens.issue(PLAYER, SESSION, datetime.now(UTC))
    path = f"/v1/game-access/invites/{invite}/ticket"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.post(path)).status_code == 401
        reply = await client.post(path, headers={"Authorization": f"Bearer {access}"})
    assert reply.status_code == 200 and reply.headers["Cache-Control"] == "no-store"
    assert verifier(keys).verify(reply.json()["ticket"]) == InvitedPlayer(
        str(PLAYER), str(invite), str(peer), int(until.timestamp()), IDENTITY.username
    )


@pytest.mark.parametrize(
    "private",
    [
        {"invite_id": str(uuid4())},
        {"peer_id": str(uuid4()), "join_until": NOW + 100},
        {"invite_id": str(uuid4()), "peer_id": str(PLAYER), "join_until": NOW + 100},
        {"invite_id": str(uuid4()), "peer_id": str(uuid4()), "join_until": NOW},
        {"invite_id": "untrusted", "peer_id": str(uuid4()), "join_until": NOW + 100},
    ],
)
def test_invalid_private_claims_cannot_fall_back_to_public_search(keys, private):
    assert verifier(keys, clock=lambda: NOW).verify(signed(keys, {**claims(), **private})) is None


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "ORDINARY"},
        {"server_url": "wss://attacker/ws"},
        {"player_id": str(uuid4())},
        {"ticket": "private-supplied-token"},
        {"mode": 1},
    ],
)
async def test_ticket_request_cannot_choose_identity_or_target_or_echo_secrets(api, body):
    client, _, access = api
    reply = await client.post(
        "/v1/game-access/ticket", json=body, headers={"Authorization": f"Bearer {access}"}
    )
    assert reply.status_code == 422
    assert reply.json() == {"detail": "Invalid request"}


async def test_absent_game_configuration_returns_503_after_account_authentication():
    auth = SessionAuth()
    app = game_app(auth)
    access = auth.tokens.issue(PLAYER, SESSION, datetime.now(UTC))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.post("/v1/game-access/ticket")).status_code == 401
        reply = await client.post(
            "/v1/game-access/ticket", headers={"Authorization": f"Bearer {access}"}
        )
        assert reply.status_code == 503
        assert reply.headers["Cache-Control"] == "no-store"


def test_optional_runtime_configuration_loads_private_key_or_disables_issuance(keys, tmp_path):
    private = tmp_path / "private.pem"
    private.write_bytes(keys[0])
    assert optional_game_ticket_service(settings()) is None
    configured = settings(game_ticket_private_key=private, game_server_url=TARGET)
    assert optional_game_ticket_service(configured).issue(IDENTITY).player_id == PLAYER
    private.unlink()
    assert optional_game_ticket_service(configured) is None


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/ws",
        "ws://localhost/ws",
        "ws://192.0.2.1/ws",
        "wss://u:p@localhost/ws",
        "wss://localhost/ws?ticket=secret",
        "wss://localhost/ws#secret",
        "wss://localhost/",
        "wss://localhost:0/ws",
        "wss://localhost:65536/ws",
        "wss://localhost/ws\n",
    ],
)
def test_game_destination_rejects_unsafe_urls(url):
    with pytest.raises(ValueError):
        settings(
            game_server_url=url,
            allow_insecure_local=False,
            grpc_tls_cert="cert",
            grpc_tls_key="key",
        )


def test_insecure_game_destination_requires_explicit_loopback_development():
    assert settings(game_server_url="ws://127.0.0.1:8765/ws").game_server_url
    assert settings(game_server_url="ws://[::1]:8765/ws").game_server_url
    with pytest.raises(ValueError):
        settings(game_server_url="ws://game-server:8765/ws")
    for ttl in (0, 121, True):
        with pytest.raises(ValueError):
            settings(game_ticket_seconds=ttl)


def test_secret_file_configuration_preserves_value_and_rejects_ambiguity(monkeypatch, tmp_path):
    path = tmp_path / "secret"
    path.write_text("secret with spaces\r\n", encoding="utf-8")
    monkeypatch.setenv("EXAMPLE_SECRET_FILE", str(path))
    assert env_secret("EXAMPLE_SECRET") == "secret with spaces"
    monkeypatch.setenv("EXAMPLE_SECRET", "value")
    with pytest.raises(ValueError, match="Configure only"):
        env_secret("EXAMPLE_SECRET")


def test_game_environment_settings_and_secret_files(monkeypatch, tmp_path):
    for name in ("DATABASE_URL", "SERVICE_TOKEN", "AUTH_JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "DATABASE_URL": "postgresql+asyncpg://u:p@localhost/test",
        "SERVICE_TOKEN": SERVICE_TOKEN,
        "AUTH_JWT_SECRET": JWT_SECRET,
    }.items():
        path = tmp_path / name
        path.write_text(value + "\n", encoding="utf-8")
        monkeypatch.setenv(f"{name}_FILE", str(path))
    monkeypatch.setenv("ALLOW_INSECURE_LOCAL", "true")
    monkeypatch.setenv("GAME_TICKET_PRIVATE_KEY", str(tmp_path / "private.pem"))
    monkeypatch.setenv("GAME_SERVER_URL", TARGET)
    monkeypatch.setenv("GAME_SERVER_AUDIENCE", "test-game")
    monkeypatch.setenv("GAME_TICKET_SECONDS", "30")
    loaded = Settings.from_env()
    assert loaded.service_token == SERVICE_TOKEN and loaded.auth_jwt_secret == JWT_SECRET
    assert loaded.game_ticket_private_key == tmp_path / "private.pem"
    assert loaded.game_server_url == TARGET and loaded.game_server_audience == "test-game"
    assert loaded.game_ticket_seconds == 30
