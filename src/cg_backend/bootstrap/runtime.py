import uvicorn
from sqlalchemy.ext.asyncio import async_sessionmaker

from cg_backend.auth.application import build_auth_services
from cg_backend.auth.credentials.passwords import PasswordService
from cg_backend.auth.http import authentication_dependency
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.auth.sessions.tokens import AccessTokens
from cg_backend.config import Settings
from cg_backend.database.engine import create_engine
from cg_backend.database.readiness import DatabaseReadiness
from cg_backend.game_access.configuration import optional_game_ticket_service
from cg_backend.history.queries import MatchHistory
from cg_backend.http.app import create_app
from cg_backend.matches.grpc import create_grpc_server
from cg_backend.matches.recording import MatchResultRecorder
from cg_backend.playtests.client import PlaytestClient
from cg_backend.playtests.participants import PlaytestParticipants
from cg_backend.playtests.router import create_playtest_router
from cg_backend.playtests.service import PlaytestSignIn
from cg_backend.social.friends.service import FriendshipService
from cg_backend.social.invitations.service import InvitationService
from cg_backend.social.presence.service import PresenceService
from cg_backend.social.router import create_social_router
from cg_backend.social.snapshot import SocialSnapshotQuery
from cg_backend.statistics.queries import PlayerStatistics

from .listeners import serve


async def run(settings: Settings) -> None:
    if settings.auth_jwt_secret is None:
        raise ValueError("AUTH_JWT_SECRET is required to start the HTTP authentication API")
    engine = create_engine(settings.database_url)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        auth = build_auth_services(
            sessions,
            AccessTokens(
                settings.auth_jwt_secret,
                issuer=settings.auth_issuer,
                audience=settings.auth_audience,
                ttl_seconds=settings.auth_access_seconds,
            ),
            PasswordService(),
            refresh_ttl_seconds=settings.auth_refresh_seconds,
        )
        invitations = InvitationService(sessions)
        social_router = create_social_router(
            friends=FriendshipService(sessions),
            presence=PresenceService(sessions),
            invitations=invitations,
            snapshots=SocialSnapshotQuery(sessions),
            identity=authentication_dependency(auth.identity),
        )
        app = create_app(
            history=MatchHistory(sessions),
            statistics=PlayerStatistics(sessions),
            settings=settings,
            readiness=DatabaseReadiness(engine),
            auth=auth,
            game_ticket_service=optional_game_ticket_service(settings),
            social_router=social_router,
            invitations=invitations,
            playtest_router=(
                create_playtest_router(
                    PlaytestSignIn(
                        sessions,
                        SessionIssuer(auth.identity.tokens, settings.auth_refresh_seconds),
                        PlaytestClient(settings.playtest_access_url, settings.playtest_api_token),
                    ),
                    participants=PlaytestParticipants(sessions),
                    api_token=settings.playtest_api_token,
                )
                if settings.playtest_access_url
                else None
            ),
        )
        http_server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=settings.http_host,
                port=settings.http_port,
                log_level="info",
                proxy_headers=False,
            )
        )
        grpc_server = create_grpc_server(MatchResultRecorder(sessions), settings)
        await serve(grpc_server, http_server, settings.grpc_bind)
    finally:
        await engine.dispose()
