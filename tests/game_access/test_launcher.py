"""The external adapter relocates every game store without mutating server code."""

import os
import sys
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import APIRouter, FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from cg_backend.auth.domain import AuthIdentity
from cg_backend.game_access import launcher
from cg_backend.game_access.tickets.issuer import GameTicketService


@pytest.fixture
def configured(monkeypatch, tmp_path):
    source, data = tmp_path / "server", tmp_path / "state"
    source.mkdir()
    key = Ed25519PrivateKey.generate()
    public = tmp_path / "ticket_public.pem"
    public.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    for name, value in {
        "GAME_SERVER_SOURCE": str(source),
        "GAME_DATA_DIRECTORY": str(data),
        "GAME_TICKET_PUBLIC_KEY": str(public),
        "GAME_SERVER_AUDIENCE": "mobachess-local",
        "GAME_TICKET_SECONDS": "45",
        "GAME_BEHIND_PROXY": "true",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("MOBACHESS_BACKEND_TOKEN_FILE", raising=False)
    captured = {}

    def server_settings(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            **kwargs,
            host="0.0.0.0",
            port=8765,
            tls_certificate=None,
            tls_key=None,
            max_message_bytes=16384,
        )

    def create_app(settings, *, verifier, sandbox_verifier=None):
        app = FastAPI()
        app.settings, app.verifier = settings, verifier
        app.sandbox_verifier = sandbox_verifier
        app.state.runtime = SimpleNamespace(queue=OrderedDict(), player_rooms={})
        return app

    monkeypatch.setattr(
        launcher,
        "_import_server",
        lambda path: (create_app, server_settings, lambda *args: APIRouter()),
    )
    return source, data, captured


def test_factory_forces_production_admission_and_external_storage(configured):
    source, data, captured = configured
    app = launcher.factory()
    assert captured["local_mode"] is False and captured["local_player_ids"] == {}
    assert captured["result_directory"] == data / "results"
    assert captured["draft_directory"] == data / "drafts"
    assert captured["room_directory"] == data / "rooms"
    assert app.verifier.verify("alice-local") is None
    assert app.sandbox_verifier.verify("alice-local") is None
    assert list(source.iterdir()) == []


def test_source_and_data_must_not_overlap(configured, monkeypatch):
    source, _, _ = configured
    for path in (source, source / "state", source.parent):
        monkeypatch.setenv("GAME_DATA_DIRECTORY", str(path))
        with pytest.raises(ValueError, match="separate"):
            launcher.factory()
    monkeypatch.delenv("GAME_DATA_DIRECTORY")
    with pytest.raises(ValueError, match="required"):
        launcher.factory()


def test_plaintext_external_listener_requires_explicit_proxy(configured, monkeypatch):
    monkeypatch.setenv("GAME_BEHIND_PROXY", "false")
    monkeypatch.setenv("ALLOW_INSECURE_LOCAL", "true")
    with pytest.raises(ValueError, match="WSS TLS"):
        launcher.factory()
    monkeypatch.setenv("GAME_BEHIND_PROXY", "yes")
    with pytest.raises(ValueError, match="true or false"):
        launcher.factory()


def test_launcher_reads_backend_service_token_from_file(configured, monkeypatch, tmp_path):
    path = tmp_path / "backend_token"
    path.write_text("service-" + "s" * 32 + "\n", encoding="utf-8")
    monkeypatch.setenv("MOBACHESS_BACKEND_TOKEN_FILE", str(path))
    monkeypatch.delenv("MOBACHESS_BACKEND_TOKEN", raising=False)
    app = launcher.factory()
    assert app.settings.backend_token == "service-" + "s" * 32


@pytest.mark.parametrize("namespace", [False, True])
def test_game_package_must_come_entirely_from_configured_source(tmp_path, namespace):
    source = tmp_path / "source"
    local = source / "mobachess_core"
    foreign = tmp_path / "installed" / "mobachess_core"
    package = SimpleNamespace(
        __path__=[str(local)],
        __file__=None if namespace else str(local / "__init__.py"),
    )
    assert launcher._package_from_source(package, source)
    package.__path__.append(str(foreign))
    assert not launcher._package_from_source(package, source)
    if not namespace:
        package.__path__ = [str(local)]
        package.__file__ = str(foreign / "__init__.py")
        assert not launcher._package_from_source(package, source)


def test_import_setup_disables_bytecode_before_external_import(monkeypatch, tmp_path):
    # Invalid layout still must disable Python's implicit source writes first.
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    with pytest.raises(ValueError, match="supported server layout"):
        launcher._import_server(tmp_path)
    assert sys.dont_write_bytecode is True
    assert os.environ["PYTHONDONTWRITEBYTECODE"] == "1"


def test_existing_storage_symlink_cannot_escape_to_source(configured):
    source, data, _ = configured
    data.mkdir()
    try:
        (data / "results").symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("This Windows account cannot create directory symlinks")
    with pytest.raises(ValueError, match="inside GAME_DATA_DIRECTORY"):
        launcher.factory()


def test_real_read_only_server_accepts_long_jwt_and_rejects_local_ticket(monkeypatch, tmp_path):
    source_name = os.getenv("TEST_GAME_SERVER_SOURCE")
    if not source_name:
        pytest.skip("Set TEST_GAME_SERVER_SOURCE for the unmodified-server admission check")
    source = Path(source_name).resolve(strict=True)
    private = Ed25519PrivateKey.generate()
    public = tmp_path / "ticket_public.pem"
    public.write_bytes(
        private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    data = tmp_path / "state"
    for name, value in {
        "GAME_SERVER_SOURCE": str(source),
        "GAME_DATA_DIRECTORY": str(data),
        "GAME_TICKET_PUBLIC_KEY": str(public),
        "GAME_SERVER_AUDIENCE": "mobachess-local",
        "GAME_TICKET_SECONDS": "45",
        "GAME_BEHIND_PROXY": "true",
        # Explicit constructor values must override even unsafe storage/local env settings.
        "MOBACHESS_LOCAL_MODE": "true",
        "MOBACHESS_RESULT_DIRECTORY": str(source / "results"),
        "MOBACHESS_DRAFT_DIRECTORY": str(source / "drafts"),
        "MOBACHESS_ROOM_DIRECTORY": str(source / "rooms"),
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("MOBACHESS_BACKEND_TARGET", "MOBACHESS_BACKEND_TOKEN_FILE"):
        monkeypatch.delenv(name, raising=False)
    package_sources = (
        source / "apps" / "game_server" / "src",
        source / "packages" / "game_core" / "src",
        source / "packages" / "rpc_contracts" / "src",
    )

    def bytecode_files():
        return {
            str(file): file.stat().st_mtime_ns
            for directory in package_sources
            for file in directory.rglob("*.pyc")
        }

    before_bytecode, before_cwd = bytecode_files(), Path.cwd()
    app = launcher.factory()
    player, session = uuid4(), uuid4()
    ticket_service = GameTicketService(
        private_pem, audience="mobachess-local", server_url="wss://localhost:8443/ws"
    )
    identity = AuthIdentity(player, "alice", session)
    issued = ticket_service.issue(identity)
    sandbox_ticket = ticket_service.issue(identity, mode="SANDBOX")
    assert len(issued.ticket) > 256

    def command(ticket):
        return {
            "protocol_version": 1,
            "type": "Authenticate",
            "request_id": str(uuid4()),
            "payload": {"ticket": ticket},
        }

    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 200
        with client.websocket_connect("/ws") as socket:
            socket.send_json(command(issued.ticket))
            authenticated = socket.receive_json()
            assert authenticated["type"] == "Authenticated"
            assert authenticated["payload"]["player_id"] == str(player)
            match_connection = app.state.runtime.connections[str(player)]
            with client.websocket_connect("/ws/sandbox") as editor:
                editor.send_json(command(sandbox_ticket.ticket))
                greeting = editor.receive_json()
                assert greeting["type"] == "Authenticated"
                assert greeting["payload"]["player_id"] == str(player)
                editor.send_json(
                    {
                        "protocol_version": 1,
                        "type": "SandboxJoin",
                        "request_id": str(uuid4()),
                        "payload": {},
                    }
                )
                assert editor.receive_json()["payload"]["accepted"] is True
                assert editor.receive_json()["type"] == "MatchFound"
                snapshot = editor.receive_json()
                assert snapshot["type"] == "Snapshot"
                assert snapshot["payload"]["sandbox"]["enabled"] is True
                assert app.state.runtime.connections[str(player)] is match_connection
                assert not app.state.runtime.queue
            assert app.state.runtime.connections[str(player)] is match_connection
        with client.websocket_connect("/ws") as socket:
            socket.send_json(command("alice-local"))
            with pytest.raises(WebSocketDisconnect) as failure:
                socket.receive_json()
            assert failure.value.code == 4401
        for path, invalid_ticket in (
            ("/ws/sandbox", "alice-local"),
            ("/ws/sandbox", issued.ticket),
            ("/ws", sandbox_ticket.ticket),
        ):
            with client.websocket_connect(path) as socket:
                socket.send_json(command(invalid_ticket))
                with pytest.raises(WebSocketDisconnect) as failure:
                    socket.receive_json()
                assert failure.value.code in {4400, 4401}
    assert bytecode_files() == before_bytecode
    assert Path.cwd() == before_cwd
    assert (data / "rooms").is_dir()
