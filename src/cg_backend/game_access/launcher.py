"""Launch an unmodified, read-only MobaChess source tree via its public app factory.

Run from the backend installation. All mutable game state lives under
GAME_DATA_DIRECTORY, outside GAME_SERVER_SOURCE. The launcher never installs,
generates code, changes cwd, or writes bytecode into the source project.
"""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

from fastapi import FastAPI

from cg_backend.config import env_secret
from cg_backend.game_access.admission import ConnectionTicketVerifier
from cg_backend.game_access.matchmaking.lobby import InviteLobby
from cg_backend.game_access.targets import is_loopback
from cg_backend.game_access.tickets.verifier import GameTicketVerifier


def _flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name, str(default)).lower()
    if value not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return value == "true"


def _is_within(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _source_and_data() -> tuple[Path, Path]:
    source_name, data_name = os.getenv("GAME_SERVER_SOURCE"), os.getenv("GAME_DATA_DIRECTORY")
    if not source_name or not data_name:
        raise ValueError("GAME_SERVER_SOURCE and GAME_DATA_DIRECTORY are required")
    source = Path(source_name).resolve(strict=True)
    data = Path(data_name).resolve()
    if not source.is_dir():
        raise ValueError("GAME_SERVER_SOURCE must be a directory")
    if _is_within(data, source) or _is_within(source, data):
        raise ValueError("GAME_DATA_DIRECTORY must be separate from GAME_SERVER_SOURCE")
    # Validate each mutable path, including any pre-existing symlink/junction.
    for name in ("results", "drafts", "rooms", "invitations/claims.sqlite3"):
        directory = (data / name).resolve()
        if not _is_within(directory, data) or _is_within(directory, source):
            raise ValueError("Game storage directories must stay inside GAME_DATA_DIRECTORY")
    return source, data


def _package_from_source(package: ModuleType, source: Path) -> bool:
    # Namespace packages have no __file__ and can combine multiple source directories.
    locations = [Path(path).resolve() for path in package.__path__]
    if package.__file__ is not None:
        locations.append(Path(package.__file__).resolve())
    return bool(locations) and all(_is_within(location, source) for location in locations)


def _import_server(source: Path) -> tuple[Any, Any, Any]:
    # Must be set before the first external package import, including namespace packages.
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    package_sources = (
        source / "apps" / "game_server" / "src",
        source / "packages" / "game_core" / "src",
        source / "packages" / "rpc_contracts" / "src",
    )
    if any(not directory.is_dir() for directory in package_sources):
        raise ValueError("GAME_SERVER_SOURCE does not contain the supported server layout")
    for directory in reversed(package_sources):
        sys.path.insert(0, str(directory))
    # Fail if a different installed checkout was imported first.
    import mobachess_core
    import mobachess_rpc
    import mobachess_server

    packages = (mobachess_server, mobachess_core, mobachess_rpc)
    if not all(_package_from_source(package, source) for package in packages):
        raise ValueError("Game packages must be imported from GAME_SERVER_SOURCE")

    from mobachess_server.app import create_app
    from mobachess_server.connection.router import create_connection_router
    from mobachess_server.settings import Settings as ServerSettings

    return create_app, ServerSettings, create_connection_router


def _configured_app() -> tuple[Any, Any]:
    source, data = _source_and_data()
    public_key_name = os.getenv("GAME_TICKET_PUBLIC_KEY")
    if not public_key_name:
        raise ValueError("GAME_TICKET_PUBLIC_KEY is required")
    verifier = GameTicketVerifier(
        Path(public_key_name).read_bytes(),
        audience=os.getenv("GAME_SERVER_AUDIENCE", "mobachess-local"),
        max_ttl_seconds=int(os.getenv("GAME_TICKET_SECONDS", "45")),
    )
    create_app, server_settings_type, create_connection_router = _import_server(source)
    overrides: dict[str, Any] = {
        "local_mode": False,
        "local_player_ids": {},
        "result_directory": data / "results",
        "draft_directory": data / "drafts",
        "room_directory": data / "rooms",
    }
    if os.getenv("MOBACHESS_BACKEND_TOKEN_FILE"):
        overrides["backend_token"] = env_secret("MOBACHESS_BACKEND_TOKEN")
    settings = server_settings_type(**overrides)
    if bool(settings.tls_certificate) != bool(settings.tls_key):
        raise ValueError("Game TLS certificate and key must be configured together")
    if not settings.tls_certificate:
        behind_proxy = _flag("GAME_BEHIND_PROXY")
        local_development = _flag("ALLOW_INSECURE_LOCAL") and is_loopback(settings.host)
        if not behind_proxy and not local_development:
            raise ValueError(
                "WSS TLS is required unless behind an explicit TLS proxy or loopback dev"
            )
    admission = ConnectionTicketVerifier(verifier, max_message_bytes=settings.max_message_bytes)
    sandbox_verifier = GameTicketVerifier(
        Path(public_key_name).read_bytes(),
        audience=os.getenv("GAME_SERVER_AUDIENCE", "mobachess-local"),
        max_ttl_seconds=int(os.getenv("GAME_TICKET_SECONDS", "45")),
        mode="SANDBOX",
    )
    sandbox_admission = ConnectionTicketVerifier(
        sandbox_verifier, max_message_bytes=settings.max_message_bytes
    )
    app = create_app(settings, verifier=admission, sandbox_verifier=sandbox_admission)
    lobby = InviteLobby(app.state.runtime, data / "invitations")
    native_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(game):
        async with native_lifespan(game) as state:
            await asyncio.to_thread(lobby.claims.recover, dict(lobby.runtime.player_rooms))
            yield state

    app.router.lifespan_context = lifespan
    websocket = FastAPI()
    websocket.include_router(create_connection_router(lobby, settings, admission))
    secured = admission.wrap(app, websocket_app=websocket)
    return sandbox_admission.wrap(secured, websocket_path="/ws/sandbox"), settings


def factory() -> Any:
    """Uvicorn-compatible app factory with secure admission and relocated storage."""
    app, _ = _configured_app()
    return app


def main() -> None:
    try:
        app, settings = _configured_app()
    except (OSError, ValueError, TypeError, ImportError) as error:
        # Exceptions from secrets or Pydantic may contain values; emit only their type.
        raise SystemExit(f"Invalid game server configuration ({type(error).__name__})") from None
    import uvicorn

    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        ssl_certfile=str(settings.tls_certificate) if settings.tls_certificate else None,
        ssl_keyfile=str(settings.tls_key) if settings.tls_key else None,
        ws_max_size=settings.max_message_bytes,
        workers=1,
        proxy_headers=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
