from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.players.models import Player
from cg_backend.statistics import updates

from .models import DraftAction, DraftPlacement, Match, MatchPlayer
from .result import FinalResult


class ResultConflict(ValueError):
    """The match already exists with different semantic facts."""


class UnknownPlayer(ValueError):
    """A participant is not registered in the backend player registry."""


class MatchResultRecorder:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self._sessions = sessions

    async def submit(self, result: FinalResult) -> str:
        payload = result.canonical_payload()
        async with self._sessions.begin() as session:
            if await _insert_match(session, result, payload):
                await _store_participants(session, result)
                await _store_draft(session, result)
                # All requests lock stats in the same UUID order, including reversed colours.
                for player in sorted(result.players, key=lambda player: player.player_id.int):
                    await updates.apply_player_outcome(session, player)
                status = "STORED"
            else:
                # A concurrent insert committed before ON CONFLICT returned. This read sees it.
                previous = await session.scalar(
                    select(Match.payload).where(Match.match_id == result.match_id)
                )
                if previous != payload:
                    raise ResultConflict("match_id already has a different result")
                status = "ALREADY_STORED"
        return status


async def _insert_match(
    session: AsyncSession, result: FinalResult, payload: dict[str, Any]
) -> bool:
    inserted = await session.scalar(
        pg_insert(Match)
        .values(
            match_id=result.match_id,
            mode=result.mode,
            schema_version=result.schema_version,
            winner=result.winner,
            reason=result.reason,
            started_at=result.started_at,
            finished_at=result.finished_at,
            rules_version=result.rules_version,
            catalog_version=result.catalog_version,
            balance_version=result.balance_version,
            payload=payload,
            fingerprint=result.fingerprint(),
        )
        .on_conflict_do_nothing(index_elements=[Match.match_id])
        .returning(Match.match_id)
    )
    return inserted is not None


async def _store_participants(session: AsyncSession, result: FinalResult) -> None:
    ids = {player.player_id for player in result.players}
    known = await session.scalars(select(Player.player_id).where(Player.player_id.in_(ids)))
    if set(known) != ids:
        raise UnknownPlayer("All participants must be registered")
    await session.execute(
        insert(MatchPlayer),
        [
            {
                "match_id": result.match_id,
                "side": player.side,
                "player_id": player.player_id,
                "outcome": player.outcome,
            }
            for player in result.players
        ],
    )


async def _store_draft(session: AsyncSession, result: FinalResult) -> None:
    if result.draft.actions:
        await session.execute(
            insert(DraftAction),
            [
                {
                    "match_id": result.match_id,
                    "action_index": action.index,
                    "side": action.side,
                    "kind": action.kind,
                    "hero_id": action.hero_id,
                    "automatic": action.automatic,
                    "elapsed_ns": action.elapsed_ns,
                }
                for action in result.draft.actions
            ],
        )
    placements = [
        {
            "match_id": result.match_id,
            "side": lineup.side,
            "hero_id": hero.hero_id,
            "x": hero.x,
            "y": hero.y,
        }
        for lineup in result.draft.lineups
        for hero in lineup.heroes
    ]
    if placements:
        await session.execute(insert(DraftPlacement), placements)
