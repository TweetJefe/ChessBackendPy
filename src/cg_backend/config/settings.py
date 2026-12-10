"""Validated process configuration; secrets never appear in repr()."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from .environment import env_secret


def _valid_token(value: str) -> bool:
    return len(value) >= 32 and all(33 <= ord(character) <= 126 for character in value)


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    service_token: str = field(repr=False)
    player_tokens: dict[str, UUID] = field(default_factory=dict, repr=False)
    grpc_bind: str = "127.0.0.1:50051"
    http_host: str = "127.0.0.1"
    http_port: int = 8000
    allow_insecure_local: bool = False
    grpc_tls_cert: Path | None = None
    grpc_tls_key: Path | None = None
    auth_jwt_secret: str | None = field(default=None, repr=False)
    auth_access_seconds: int = 900
    auth_refresh_seconds: int = 2_592_000
    auth_issuer: str = "cg-backend"
    auth_audience: str = "cg-api"
    allow_legacy_player_tokens: bool = False
    game_ticket_private_key: Path | None = field(default=None, repr=False)
    game_server_url: str | None = None
    game_server_audience: str = "mobachess-local"
    game_ticket_seconds: int = 45
    playtest_access_url: str | None = None
    playtest_api_token: str | None = field(default=None, repr=False)
    playtest_allow_http: bool = False

    def __post_init__(self) -> None:
        if bool(self.playtest_access_url) != bool(self.playtest_api_token):
            raise ValueError("Configure PLAYTEST_ACCESS_URL and PLAYTEST_API_TOKEN together")
        if self.playtest_api_token is not None:
            if not _valid_token(self.playtest_api_token) or self.playtest_api_token in {
                self.service_token,
                self.auth_jwt_secret,
            }:
                raise ValueError("PLAYTEST_API_TOKEN requires a distinct secret, at least 32 chars")
            url = urlsplit(self.playtest_access_url)
            if (
                url.scheme not in {"https", "http"}
                or not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
                or (
                    url.scheme == "http"
                    and not self.playtest_allow_http
                    and url.hostname not in {"localhost", "127.0.0.1", "::1"}
                )
            ):
                raise ValueError("PLAYTEST_ACCESS_URL requires HTTPS or explicitly trusted HTTP")
        if type(self.playtest_allow_http) is not bool:
            raise ValueError("PLAYTEST_ALLOW_HTTP must be a boolean")
        if not self.database_url.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use postgresql+asyncpg://")
        if not _valid_token(self.service_token):
            raise ValueError(
                "SERVICE_TOKEN must contain at least 32 visible ASCII characters without spaces"
            )
        if any(not _valid_token(token) for token in self.player_tokens):
            raise ValueError(
                "Player tokens must contain at least 32 visible ASCII characters without spaces"
            )
        if self.service_token in self.player_tokens:
            raise ValueError("Service credentials must be distinct from player credentials")
        if self.player_tokens and not (
            self.allow_legacy_player_tokens and self.allow_insecure_local
        ):
            raise ValueError(
                "PLAYER_TOKENS_JSON requires ALLOW_LEGACY_PLAYER_TOKENS=true "
                "and ALLOW_INSECURE_LOCAL=true"
            )
        if self.auth_jwt_secret == "":
            object.__setattr__(self, "auth_jwt_secret", None)
        if self.auth_jwt_secret is not None:
            if not _valid_token(self.auth_jwt_secret):
                raise ValueError(
                    "AUTH_JWT_SECRET must contain at least 32 visible ASCII characters "
                    "without spaces"
                )
            if self.auth_jwt_secret == self.service_token:
                raise ValueError("AUTH_JWT_SECRET must be distinct from SERVICE_TOKEN")
        if not 60 <= self.auth_access_seconds <= 3_600:
            raise ValueError("AUTH_ACCESS_SECONDS must be between 60 and 3600")
        if not 3_600 <= self.auth_refresh_seconds <= 7_776_000:
            raise ValueError("AUTH_REFRESH_SECONDS must be between 3600 and 7776000")
        if self.auth_refresh_seconds <= self.auth_access_seconds:
            raise ValueError("AUTH_REFRESH_SECONDS must exceed AUTH_ACCESS_SECONDS")
        for name, value in (
            ("AUTH_ISSUER", self.auth_issuer),
            ("AUTH_AUDIENCE", self.auth_audience),
        ):
            if not value or len(value) > 128 or not all(33 <= ord(c) <= 126 for c in value):
                raise ValueError(f"{name} must contain 1 to 128 visible ASCII characters")
        if not 1 <= self.http_port <= 65535:
            raise ValueError("HTTP_PORT must be between 1 and 65535")
        if type(self.game_ticket_seconds) is not int or not 1 <= self.game_ticket_seconds <= 120:
            raise ValueError("GAME_TICKET_SECONDS must be between 1 and 120")
        if (
            not self.game_server_audience
            or len(self.game_server_audience) > 128
            or not all(33 <= ord(c) <= 126 for c in self.game_server_audience)
        ):
            raise ValueError("GAME_SERVER_AUDIENCE must contain 1 to 128 visible ASCII characters")
        if self.game_server_url is not None:
            from cg_backend.game_access.targets import validate_server_url

            validate_server_url(
                self.game_server_url, allow_insecure_local=self.allow_insecure_local
            )
        host, separator, port = self.grpc_bind.rpartition(":")
        if not separator or not port.isdecimal() or not 1 <= int(port) <= 65535:
            raise ValueError("GRPC_BIND must be host:port")
        if bool(self.grpc_tls_cert) != bool(self.grpc_tls_key):
            raise ValueError("GRPC_TLS_CERT and GRPC_TLS_KEY must be configured together")
        if self.allow_insecure_local:
            if host not in {"127.0.0.1", "localhost", "[::1]"}:
                raise ValueError("Insecure gRPC is restricted to loopback")
            if self.http_host not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("Insecure HTTP is restricted to loopback")
        elif self.grpc_tls_cert is None:
            raise ValueError("gRPC TLS is required; ALLOW_INSECURE_LOCAL=true is local-only")

    @classmethod
    def from_env(cls) -> Settings:
        try:
            player_tokens = {
                token: UUID(player_id)
                for token, player_id in json.loads(os.getenv("PLAYER_TOKENS_JSON", "{}")).items()
            }
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("PLAYER_TOKENS_JSON must map tokens to player UUIDs") from error
        insecure = os.getenv("ALLOW_INSECURE_LOCAL", "false").lower()
        if insecure not in {"true", "false"}:
            raise ValueError("ALLOW_INSECURE_LOCAL must be true or false")
        legacy = os.getenv("ALLOW_LEGACY_PLAYER_TOKENS", "false").lower()
        if legacy not in {"true", "false"}:
            raise ValueError("ALLOW_LEGACY_PLAYER_TOKENS must be true or false")
        playtest_http = os.getenv("PLAYTEST_ALLOW_HTTP", "false").lower()
        if playtest_http not in {"true", "false"}:
            raise ValueError("PLAYTEST_ALLOW_HTTP must be true or false")
        return cls(
            database_url=env_secret("DATABASE_URL"),
            service_token=env_secret("SERVICE_TOKEN"),
            player_tokens=player_tokens,
            grpc_bind=os.getenv("GRPC_BIND", "127.0.0.1:50051"),
            http_host=os.getenv("HTTP_HOST", "127.0.0.1"),
            http_port=int(os.getenv("HTTP_PORT", "8000")),
            allow_insecure_local=insecure == "true",
            grpc_tls_cert=Path(os.environ["GRPC_TLS_CERT"]) if os.getenv("GRPC_TLS_CERT") else None,
            grpc_tls_key=Path(os.environ["GRPC_TLS_KEY"]) if os.getenv("GRPC_TLS_KEY") else None,
            auth_jwt_secret=env_secret("AUTH_JWT_SECRET") or None,
            auth_access_seconds=int(os.getenv("AUTH_ACCESS_SECONDS", "900")),
            auth_refresh_seconds=int(os.getenv("AUTH_REFRESH_SECONDS", "2592000")),
            auth_issuer=os.getenv("AUTH_ISSUER", "cg-backend"),
            auth_audience=os.getenv("AUTH_AUDIENCE", "cg-api"),
            allow_legacy_player_tokens=legacy == "true",
            game_ticket_private_key=(
                Path(os.environ["GAME_TICKET_PRIVATE_KEY"])
                if os.getenv("GAME_TICKET_PRIVATE_KEY")
                else None
            ),
            game_server_url=os.getenv("GAME_SERVER_URL") or None,
            game_server_audience=os.getenv("GAME_SERVER_AUDIENCE", "mobachess-local"),
            game_ticket_seconds=int(os.getenv("GAME_TICKET_SECONDS", "45")),
            playtest_access_url=os.getenv("PLAYTEST_ACCESS_URL") or None,
            playtest_api_token=env_secret("PLAYTEST_API_TOKEN") or None,
            playtest_allow_http=playtest_http == "true",
        )
