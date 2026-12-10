"""Подписанный Telegram-вход → мини-апп → платформа → игровой билет по реальному HTTP."""

import hashlib
import hmac
import json
import socket
import threading
import time
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx
import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from cg_backend.auth.application import build_auth_services
from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.auth.sessions.tokens import AccessTokens
from cg_backend.game_access.tickets.issuer import GameTicketService
from cg_backend.history.queries import MatchHistory
from cg_backend.http.app import create_app
from cg_backend.playtests.client import PlaytestClient
from cg_backend.playtests.participants import PlaytestParticipants
from cg_backend.playtests.router import create_playtest_router
from cg_backend.playtests.service import PlaytestSignIn
from cg_backend.statistics.queries import PlayerStatistics
from tests.support.http import account_settings, ready

pytest.importorskip("cg_playtest")
from cg_playtest.api import create_app as access_app  # noqa: E402
from cg_playtest.database import Database  # noqa: E402
from cg_playtest.participants import PlatformParticipants  # noqa: E402
from cg_playtest.service import AccessService  # noqa: E402

pytestmark = pytest.mark.postgres


async def test_miniapp_nickname_key_game_ticket_and_recovery_over_http(database, tmp_path):
    async with database.engine.connect() as connection:
        schema = await connection.scalar(text("SELECT current_schema()"))
    # Каждый HTTP-сервер имеет свой event loop; соединения между циклами не переиспользуются.
    engine = create_async_engine(
        database.engine.url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    sqlite = Database(tmp_path / "access.sqlite3")
    sqlite.initialize()
    access = AccessService(sqlite, "k" * 32)
    now = int(time.time())
    access.create_playtest("wave-2", "Вторая волна", now - 60, now - 60, now + 30, 30)
    listeners = [socket.socket(), socket.socket()]
    for listener in listeners:
        listener.bind(("127.0.0.1", 0))
    access_url, platform_url = [
        "http://127.0.0.1:" + str(listener.getsockname()[1]) for listener in listeners
    ]
    bot_token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    signed = {"auth_date": str(now), "user": json.dumps({"id": 123}), "query_id": "test"}
    secret = hmac.digest(b"WebAppData", bot_token.encode(), "sha256")
    check = "\n".join(f"{key}={value}" for key, value in sorted(signed.items()))
    signed["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    telegram_headers = {"Authorization": "tma " + urlencode(signed)}
    tokens = AccessTokens("j" * 32)
    auth = build_auth_services(sessions, tokens, PasswordService())
    signin = PlaytestSignIn(
        sessions, SessionIssuer(tokens, 86400), PlaytestClient(access_url, "p" * 32)
    )
    private_key = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    platform = create_app(
        history=MatchHistory(sessions),
        statistics=PlayerStatistics(sessions),
        settings=account_settings(),
        readiness=ready,
        auth=auth,
        game_ticket_service=GameTicketService(
            private_key,
            audience="playtest",
            server_url="wss://game.example/ws",
        ),
        playtest_router=create_playtest_router(
            signin,
            participants=PlaytestParticipants(sessions),
            api_token="p" * 32,
        ),
    )
    miniapp = access_app(
        access,
        "p" * 32,
        bot_token=bot_token,
        default_wave="wave-2",
        participants=PlatformParticipants(platform_url, "p" * 32),
    )
    servers = [
        uvicorn.Server(uvicorn.Config(app, log_level="error")) for app in (miniapp, platform)
    ]
    threads = [
        threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        for server, listener in zip(servers, listeners, strict=True)
    ]
    for thread in threads:
        thread.start()
    try:
        deadline = time.monotonic() + 5
        while not all(server.started for server in servers) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert all(server.started for server in servers)
        async with (
            httpx.AsyncClient(base_url=platform_url) as client,
            httpx.AsyncClient(
                base_url=access_url,
                headers=telegram_headers,
            ) as mini,
        ):
            response = await mini.post(
                "/playtest/api/enroll",
                json={
                    "wave": "wave-2",
                    "username": "Shadow",
                },
            )
            assert response.status_code == 200
            card = response.json()
            assert card["username"] == "shadow" and card["invitation"]["number"] == 1
            assert card["wave"]["issued"] == 1 and card["wave"]["capacity"] == 30
            body = {"code": card["invitation"]["code"], "attempt_secret": "a" * 43}
            response = await client.post("/v1/auth/playtest", json=body)
            assert response.status_code == 200
            pair = response.json()
            assert pair["username"] == "shadow" and pair["auth_method"] == "playtest"
            headers = {"Authorization": "Bearer " + pair["access_token"]}
            assert (await client.get("/v1/me", headers=headers)).json()["username"] == "shadow"
            ticket = await client.post("/v1/game-access/ticket", headers=headers)
            assert ticket.status_code == 200
            assert ticket.json()["player_id"] == pair["player_id"]
            assert datetime.fromisoformat(ticket.json()["expires_at"]) == datetime.fromtimestamp(
                now + 30,
                UTC,
            )
            assert (
                await client.post(
                    "/v1/auth/playtest",
                    json={
                        **body,
                        "attempt_secret": "b" * 43,
                    },
                )
            ).status_code == 409
            await client.post("/v1/auth/logout", json={"refresh_token": pair["refresh_token"]})
            assert (await client.get("/v1/me", headers=headers)).status_code == 401
            login_reply = await mini.post("/playtest/api/login", json={"wave": "wave-2"})
            assert login_reply.status_code == 200
            login = login_reply.json()["invitation"]["login_code"]
            recovered = await client.post(
                "/v1/auth/playtest",
                json={
                    "code": login,
                    "attempt_secret": "c" * 43,
                },
            )
            assert recovered.status_code == 200
            assert recovered.json()["player_id"] == pair["player_id"]
            assert recovered.json()["username"] == "shadow"
            assert access.statistics("wave-2")["issued"] == 1
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(timeout=5)
        for listener in listeners:
            listener.close()
        sqlite.close()
        await engine.dispose()
