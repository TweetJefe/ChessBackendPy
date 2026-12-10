"""HTTP credentials stay private and account routes use authenticated identities."""

from dataclasses import replace
from uuid import UUID

import httpx
import pytest

from cg_backend.auth.domain import (
    InvalidCredentials,
    InvalidCurrentPassword,
    InvalidInput,
    InvalidRecoveryKey,
    InvalidToken,
    SessionNotFound,
    UsernameTaken,
)
from cg_backend.auth.schemas import (
    Credentials,
    RecoveryKeyRequest,
    RecoveryKeyResponse,
    RecoveryRequest,
    RefreshRequest,
    RegistrationResponse,
    TokenResponse,
)
from cg_backend.config import Settings
from cg_backend.http.app import create_app
from tests.support.auth import ACCESS, IDENTITY, KEY, PAIR, PLAYER, REFRESH, SESSION, FakeAuth
from tests.support.http import JWT_SECRET, SERVICE_TOKEN, account_settings, ready

OTHER_SESSION = UUID("00000000-0000-0000-0000-000000000003")
PASSWORD = "  preserved password  "


class FakeMatches:
    def __init__(self):
        self.reads = []

    async def history(self, player_id, limit, offset):
        self.reads.append(("history", player_id, limit, offset))
        return []

    async def details(self, player_id, match_id):
        self.reads.append(("details", player_id, match_id))
        return {"match_id": str(match_id)}

    async def stats(self, player_id):
        self.reads.append(("stats", player_id))
        return {"matches": 0}


@pytest.fixture
async def api():
    auth, matches = FakeAuth(), FakeMatches()
    app = create_app(
        history=matches,
        statistics=matches,
        settings=account_settings(),
        readiness=ready,
        auth=auth.services,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, auth, matches


@pytest.mark.parametrize("route,status", [("register", 201), ("login", 200), ("refresh", 200)])
async def test_public_token_responses_are_uncacheable_and_do_not_set_cookies(api, route, status):
    client, auth, _ = api
    body = (
        {"refresh_token": REFRESH}
        if route == "refresh"
        else {"username": "Alice", "password": PASSWORD}
    )
    reply = await client.post(f"/v1/auth/{route}", json=body)
    assert reply.status_code == status
    assert reply.headers["Cache-Control"] == "no-store"
    assert reply.headers["Pragma"] == "no-cache"
    assert "set-cookie" not in reply.headers
    assert reply.json()["access_token"] == ACCESS
    assert reply.json()["refresh_token"] == REFRESH
    assert reply.json()["player_id"] == str(PLAYER)
    assert reply.json()["token_type"] == "bearer"
    if route == "register":
        assert reply.json()["recovery_key"] == KEY
    else:
        assert "recovery_key" not in reply.json()
    expected = (route, REFRESH) if route == "refresh" else (route, "Alice", PASSWORD, None)
    assert auth.calls == [expected]


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/v1/me"),
        ("GET", "/v1/auth/sessions"),
        ("DELETE", f"/v1/auth/sessions/{SESSION}"),
        ("POST", "/v1/auth/logout-all"),
        ("POST", "/v1/auth/recovery-key"),
        ("GET", "/v1/me/matches"),
        ("GET", f"/v1/me/matches/{OTHER_SESSION}"),
        ("GET", "/v1/me/stats"),
    ],
)
async def test_account_and_history_routes_reject_missing_and_service_credentials(api, method, path):
    client, _, matches = api
    for headers in ({}, {"Authorization": f"Bearer {SERVICE_TOKEN}"}):
        reply = await client.request(method, path, headers=headers)
        assert reply.status_code == 401
        assert reply.headers["WWW-Authenticate"] == "Bearer"
    assert matches.reads == []


async def test_authenticated_account_and_history_use_the_same_verified_identity(api):
    client, auth, matches = api
    headers = {"Authorization": f"Bearer {ACCESS}"}
    reply = await client.get("/v1/me", headers=headers)
    assert reply.json() == {
        "player_id": str(PLAYER),
        "username": "alice",
        "session_id": str(SESSION),
        "auth_method": "password",
    }
    reply = await client.get("/v1/auth/sessions", headers=headers)
    assert reply.status_code == 200
    assert reply.json()[0]["current"] is True
    assert reply.json()[0]["device_name"] is None
    assert reply.headers["Cache-Control"] == "no-store"
    assert set(reply.json()[0]) == {
        "session_id",
        "created_at",
        "last_used_at",
        "expires_at",
        "current",
        "device_name",
    }
    reply = await client.delete(f"/v1/auth/sessions/{OTHER_SESSION}", headers=headers)
    assert reply.status_code == 204 and reply.content == b""
    assert ("revoke", IDENTITY, OTHER_SESSION) in auth.calls
    reply = await client.post("/v1/auth/logout-all", headers=headers)
    assert reply.status_code == 204 and reply.content == b""
    assert ("logout_all", IDENTITY) in auth.calls
    assert (await client.get("/v1/me/matches?limit=7&offset=2", headers=headers)).status_code == 200
    assert (await client.get(f"/v1/me/matches/{OTHER_SESSION}", headers=headers)).status_code == 200
    assert (await client.get("/v1/me/stats", headers=headers)).status_code == 200
    assert matches.reads == [
        ("history", PLAYER, 7, 2),
        ("details", PLAYER, OTHER_SESSION),
        ("stats", PLAYER),
    ]


async def test_logout_uses_refresh_without_requiring_valid_access(api):
    client, auth, _ = api
    for token in (REFRESH, "u" * 43):
        reply = await client.post(
            "/v1/auth/logout",
            json={"refresh_token": token},
            headers={"Authorization": "Bearer expired-access"},
        )
        assert reply.status_code == 204 and reply.content == b""
    assert auth.calls == [("logout", REFRESH), ("logout", "u" * 43)]


async def test_public_recovery_and_authenticated_key_replacement_return_only_new_key(api):
    client, auth, _ = api
    response = await client.post(
        "/v1/auth/recover",
        json={"username": "Alice", "recovery_key": "O" * 43, "new_password": PASSWORD},
    )
    rotated = await client.post(
        "/v1/auth/recovery-key",
        headers={"Authorization": f"Bearer {ACCESS}"},
        json={"current_password": PASSWORD},
    )
    for reply in (response, rotated):
        assert reply.status_code == 200
        assert reply.json() == {"recovery_key": KEY}
        assert reply.headers["Cache-Control"] == "no-store"
        assert reply.headers["Pragma"] == "no-cache"
    assert auth.calls == [
        ("recover", "Alice", "O" * 43, PASSWORD),
        ("authenticate", ACCESS),
        ("replace_recovery_key", IDENTITY, PASSWORD),
    ]


@pytest.mark.parametrize(
    "headers",
    [
        [("Authorization", f"Bearer {ACCESS}"), ("Authorization", f"Bearer {ACCESS}")],
        [(b"Authorization", b"Bearer \xe9" + b"x" * 32)],
        {"Authorization": f"Bearer  {ACCESS}"},
        {"Authorization": f"Basic {ACCESS}"},
    ],
)
async def test_ambiguous_or_malformed_authorization_never_reaches_service(api, headers):
    client, auth, _ = api
    assert (await client.get("/v1/me", headers=headers)).status_code == 401
    assert auth.calls == []


@pytest.mark.parametrize(
    "route,body",
    [
        ("register", {"username": "alice", "password": "short-secret"[:8]}),
        ("login", {"username": "alice", "password": "private-password" * 10}),
        ("register", {"username": "bad username", "password": PASSWORD}),
        ("register", {"username": "alice", "password": PASSWORD, "secret-extra": REFRESH}),
        ("register", {"username": "alice", "password": {"private": PASSWORD}}),
        ("register", {"username": "alice", "password": PASSWORD, "device_name": " "}),
        ("login", {"username": "alice", "password": PASSWORD, "device_name": "x" * 81}),
        ("login", {"username": "alice", "password": PASSWORD, "device_name": "pc\nname"}),
        ("login", {"username": "alice", "password": PASSWORD, "device_name": "pc\u202ename"}),
        ("refresh", {"refresh_token": "private-refresh"}),
        ("refresh", {"refresh_token": "r" * 42 + "."}),
        ("logout", {"refresh_token": "r" * 42 + "."}),
        ("recover", {"username": "alice", "recovery_key": KEY, "new_password": "short"}),
        ("recover", {"username": "alice", "recovery_key": KEY[:17], "new_password": PASSWORD}),
    ],
)
async def test_validation_never_echoes_credentials_or_error_context(api, route, body):
    client, auth, _ = api
    reply = await client.post(f"/v1/auth/{route}", json=body)
    assert reply.status_code == 422
    assert reply.json() == {"detail": "Invalid request"}
    assert auth.calls == []


@pytest.mark.parametrize(
    "failure,status,route,body",
    [
        (UsernameTaken("private database value"), 409, "register", None),
        (InvalidCredentials("private password"), 401, "login", None),
        (InvalidInput("private validation value"), 422, "register", None),
        (InvalidToken("private refresh token"), 401, "refresh", {"refresh_token": REFRESH}),
        (
            InvalidRecoveryKey("private recovery key"),
            401,
            "recover",
            {"username": "alice", "recovery_key": KEY, "new_password": PASSWORD},
        ),
        (
            InvalidCurrentPassword("private password"),
            403,
            "recovery-key",
            {"current_password": PASSWORD},
        ),
        (SessionNotFound("private other player"), 404, f"sessions/{OTHER_SESSION}", {}),
    ],
)
async def test_domain_errors_have_stable_sanitized_http_responses(
    api, failure, status, route, body
):
    client, auth, _ = api
    auth.failure = failure
    method = "DELETE" if route.startswith("sessions/") else "POST"
    reply = await client.request(
        method,
        f"/v1/auth/{route}",
        json=body if body is not None else {"username": "alice", "password": PASSWORD},
        headers={"Authorization": f"Bearer {ACCESS}"},
    )
    assert reply.status_code == status
    assert str(failure) not in reply.text


async def test_auth_throttle_ignores_forwarded_ip_and_leaves_logout_available(api):
    client, auth, _ = api
    for attempt in range(30):
        route = "register" if attempt % 2 else "login"
        reply = await client.post(
            f"/v1/auth/{route}",
            json={"username": "alice", "password": PASSWORD},
            headers={"X-Forwarded-For": f"192.0.2.{attempt}"},
        )
        assert reply.status_code in {200, 201}
    reply = await client.post("/v1/auth/refresh", json={"refresh_token": REFRESH})
    assert reply.status_code == 429
    assert 1 <= int(reply.headers["Retry-After"]) <= 60
    assert len(auth.calls) == 30
    for route, body in (
        ("recover", {"username": "alice", "recovery_key": KEY, "new_password": PASSWORD}),
        ("recovery-key", {"current_password": PASSWORD}),
    ):
        reply = await client.post(
            f"/v1/auth/{route}", json=body, headers={"Authorization": f"Bearer {ACCESS}"}
        )
        assert reply.status_code == 429
    assert (
        await client.post("/v1/auth/logout", json={"refresh_token": REFRESH})
    ).status_code == 204


async def test_legacy_token_is_explicit_local_only_and_cannot_access_accounts():
    legacy = "legacy-" + "l" * 32
    auth, matches = FakeAuth(), FakeMatches()
    app = create_app(
        history=matches,
        statistics=matches,
        settings=account_settings(player_tokens={legacy: PLAYER}, allow_legacy_player_tokens=True),
        readiness=ready,
        auth=auth.services,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = {"Authorization": f"Bearer {legacy}"}
        assert (await client.get("/v1/me/matches", headers=headers)).status_code == 200
        for path in ("/v1/me", "/v1/auth/sessions"):
            assert (await client.get(path, headers=headers)).status_code == 401
    assert matches.reads == [("history", PLAYER, 20, 0)]


async def test_no_auth_service_does_not_mount_account_routes_or_allow_anonymous_reads():
    matches = FakeMatches()
    app = create_app(
        history=matches, statistics=matches, settings=account_settings(), readiness=ready
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/v1/me")).status_code == 404
        assert (await client.post("/v1/auth/register")).status_code == 404
        assert (await client.get("/v1/me/matches")).status_code == 401


def test_secret_models_and_settings_do_not_reveal_credentials_in_repr():
    assert PASSWORD not in repr(Credentials(username="alice", password=PASSWORD))
    assert REFRESH not in repr(RefreshRequest(refresh_token=REFRESH))
    assert ACCESS not in repr(TokenResponse.model_validate(PAIR))
    assert REFRESH not in repr(TokenResponse.model_validate(PAIR))
    assert JWT_SECRET not in repr(account_settings())
    assert SERVICE_TOKEN not in repr(account_settings())
    assert KEY not in repr(replace(PAIR, recovery_key=KEY))
    assert KEY not in repr(RegistrationResponse.model_validate(replace(PAIR, recovery_key=KEY)))
    assert KEY not in repr(RecoveryKeyResponse(recovery_key=KEY))
    assert PASSWORD not in repr(RecoveryKeyRequest(current_password=PASSWORD))
    recovery = RecoveryRequest(username="alice", recovery_key=KEY, new_password=PASSWORD)
    assert KEY not in repr(recovery) and PASSWORD not in repr(recovery)


@pytest.mark.parametrize(
    "overrides",
    [
        {"auth_jwt_secret": "short"},
        {"auth_jwt_secret": "j" * 32 + " "},
        {"auth_jwt_secret": "j" * 32 + "\n"},
        {"auth_jwt_secret": "j" * 32 + "\u00e9"},
        {"auth_jwt_secret": SERVICE_TOKEN},
        {"auth_access_seconds": 59},
        {"auth_access_seconds": 3601},
        {"auth_refresh_seconds": 3599},
        {"auth_refresh_seconds": 7_776_001},
        {"auth_access_seconds": 3600, "auth_refresh_seconds": 3600},
        {"auth_issuer": ""},
        {"auth_audience": ""},
        {"player_tokens": {"p" * 32: PLAYER}},
    ],
)
def test_auth_configuration_rejects_unsafe_values(overrides):
    with pytest.raises(ValueError):
        account_settings(**overrides)


def test_environment_auth_settings_and_strict_legacy_flag(monkeypatch):
    for key in ("PLAYER_TOKENS_JSON", "GRPC_TLS_CERT", "GRPC_TLS_KEY", "GRPC_BIND", "HTTP_HOST"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/test")
    monkeypatch.setenv("SERVICE_TOKEN", SERVICE_TOKEN)
    monkeypatch.setenv("ALLOW_INSECURE_LOCAL", "true")
    monkeypatch.setenv("AUTH_JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("AUTH_ACCESS_SECONDS", "600")
    monkeypatch.setenv("AUTH_REFRESH_SECONDS", "7200")
    monkeypatch.setenv("AUTH_ISSUER", "test-issuer")
    monkeypatch.setenv("AUTH_AUDIENCE", "test-audience")
    monkeypatch.setenv("ALLOW_LEGACY_PLAYER_TOKENS", "false")
    loaded = Settings.from_env()
    assert loaded.auth_jwt_secret == JWT_SECRET
    assert loaded.auth_access_seconds == 600
    assert loaded.auth_refresh_seconds == 7200
    assert loaded.auth_issuer == "test-issuer"
    assert loaded.auth_audience == "test-audience"
    assert loaded.allow_legacy_player_tokens is False
    monkeypatch.setenv("ALLOW_LEGACY_PLAYER_TOKENS", "yes")
    with pytest.raises(ValueError, match="ALLOW_LEGACY_PLAYER_TOKENS"):
        Settings.from_env()


async def test_runtime_requires_secret_before_opening_connections(monkeypatch):
    import cg_backend.bootstrap.runtime as runtime

    def engine_must_not_open(_url):
        pytest.fail("Runtime must reject missing JWT secret before connecting")

    monkeypatch.setattr(runtime, "create_engine", engine_must_not_open)
    with pytest.raises(ValueError, match="AUTH_JWT_SECRET"):
        await runtime.run(account_settings(auth_jwt_secret=None))
