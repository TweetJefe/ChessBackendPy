import logging

from cg_backend.config import Settings

from .tickets.issuer import GameTicketService

logger = logging.getLogger(__name__)


def optional_game_ticket_service(settings: Settings) -> GameTicketService | None:
    if settings.game_ticket_private_key is None or settings.game_server_url is None:
        return None
    try:
        return GameTicketService(
            settings.game_ticket_private_key.read_bytes(),
            audience=settings.game_server_audience,
            server_url=settings.game_server_url,
            ttl_seconds=settings.game_ticket_seconds,
            allow_insecure_local=settings.allow_insecure_local,
        )
    except (OSError, ValueError, TypeError):
        logger.warning("Game ticket signing key unavailable; game access returns 503")
        return None
