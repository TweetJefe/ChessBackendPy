from collections.abc import Awaitable, Callable

from fastapi import APIRouter, FastAPI

from cg_backend.auth.application import AuthServices
from cg_backend.auth.http import authentication_dependency, create_auth_router
from cg_backend.config import Settings
from cg_backend.game_access.router import InviteAuthorizer, create_game_access_router
from cg_backend.game_access.tickets.issuer import GameTicketService
from cg_backend.history.queries import MatchHistory
from cg_backend.history.router import create_history_router
from cg_backend.statistics.queries import PlayerStatistics
from cg_backend.statistics.router import create_statistics_router

from .errors import install_error_handlers
from .health import health_router
from .player_identity import player_identity_dependency


def create_app(
    *,
    history: MatchHistory,
    statistics: PlayerStatistics,
    settings: Settings,
    readiness: Callable[[], Awaitable[bool]],
    auth: AuthServices | None = None,
    game_ticket_service: GameTicketService | None = None,
    social_router: APIRouter | None = None,
    invitations: InviteAuthorizer | None = None,
    playtest_router: APIRouter | None = None,
) -> FastAPI:
    app = FastAPI(title="CG Python Backend", version="0.1.0")
    install_error_handlers(app)
    if playtest_router is not None:
        app.include_router(playtest_router)
    authenticator = auth.identity if auth is not None else None
    if auth is not None:
        identity = authentication_dependency(auth.identity)
        app.include_router(create_auth_router(auth, identity))
    if social_router is not None:
        app.include_router(social_router)

    app.include_router(create_game_access_router(authenticator, game_ticket_service, invitations))
    app.include_router(health_router(readiness))
    player_id = player_identity_dependency(settings, authenticator)
    app.include_router(create_history_router(history, player_id))
    app.include_router(create_statistics_router(statistics, player_id))
    return app
