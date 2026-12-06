from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

ISSUER = "cg-backend"
PURPOSE = "game_ticket"
MAX_TICKET_SECONDS = 120


@dataclass(frozen=True, slots=True)
class GameTicket:
    ticket: str = field(repr=False)
    expires_at: datetime
    server_url: str
    player_id: UUID


@dataclass(frozen=True, slots=True)
class InvitedPlayer:
    """Verified principal for a single two-player lobby, compatible with the game protocol."""

    player_id: str
    invite_id: str
    peer_id: str
    join_until: int


def validate_audience(audience: str) -> None:
    if not audience or len(audience) > 128 or not all(33 <= ord(c) <= 126 for c in audience):
        raise ValueError("Game audience must contain 1 to 128 visible ASCII characters")
