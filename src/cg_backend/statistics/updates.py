from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from cg_backend.matches.result import Outcome, Participant

from .models import PlayerStats


async def apply_player_outcome(session: AsyncSession, player: Participant) -> None:
    """Increment one player's counters inside the match recorder's transaction."""
    delta = {
        "matches": 1,
        "wins": int(player.outcome == Outcome.WIN),
        "losses": int(player.outcome == Outcome.LOSS),
        "draws": int(player.outcome == Outcome.DRAW),
    }
    await session.execute(
        insert(PlayerStats)
        .values(player_id=player.player_id, **delta)
        .on_conflict_do_update(
            index_elements=[PlayerStats.player_id],
            set_={field: getattr(PlayerStats, field) + value for field, value in delta.items()},
        )
    )
