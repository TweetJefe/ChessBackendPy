"""Real PostgreSQL acceptance tests for commit, retries and concurrent delivery."""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from cg_backend.history.queries import MatchHistory
from cg_backend.matches.models import DraftAction, DraftPlacement
from cg_backend.matches.recording import MatchResultRecorder, ResultConflict, UnknownPlayer
from cg_backend.matches.result import FinalResult
from cg_backend.statistics import updates
from cg_backend.statistics.queries import PlayerStatistics
from tests.support.database import OUTSIDER, PLAYER_A, PLAYER_B, row_counts
from tests.support.results import complete_payload, result

pytestmark = pytest.mark.postgres


async def test_migration_created_expected_revision(database):
    async with database.engine.connect() as connection:
        assert await connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0007_playtest_profiles"
        )


async def test_commit_persists_match_participants_and_correct_stats(database):
    match = result()
    assert await database.recorder.submit(match) == "STORED"
    # Independent readers see committed rows after the acknowledgement.
    history = MatchHistory(database.sessions)
    statistics = PlayerStatistics(database.sessions)
    assert await history.details(PLAYER_A, match.match_id) == match.canonical_payload()
    assert await row_counts(database) == {
        "matches": 1,
        "match_players": 2,
        "draft_actions": 0,
        "draft_placements": 0,
        "player_stats": 2,
    }
    assert await statistics.stats(PLAYER_A) == {
        "player_id": str(PLAYER_A),
        "matches": 1,
        "wins": 1,
        "losses": 0,
        "draws": 0,
        "win_rate": 1.0,
    }
    assert (await statistics.stats(PLAYER_B))["losses"] == 1


async def test_normalized_repeat_after_lost_reply_does_not_increment_stats(database):
    match = result(complete=True)
    assert await database.recorder.submit(match) == "STORED"
    repeat = match.model_dump(mode="json")
    repeat["players"].reverse()
    repeat["draft"]["lineups"].reverse()
    for lineup in repeat["draft"]["lineups"]:
        lineup["heroes"].reverse()
    repeat["finished_at"] = "2026-12-01T11:05:00+01:00"
    restarted = MatchResultRecorder(database.sessions)
    assert await restarted.submit(FinalResult.model_validate(repeat)) == "ALREADY_STORED"
    assert (await database.statistics.stats(PLAYER_A))["matches"] == 1
    assert (await row_counts(database))["matches"] == 1


async def test_repeated_draft_departure_records_loss_and_win_once_without_invented_draft(database):
    payload = result().model_dump(mode="json")
    payload["reason"] = "RESIGNATION"
    payload["winner"] = "BLACK"
    for participant in payload["players"]:
        participant["outcome"] = "LOSS" if participant["side"] == "WHITE" else "WIN"
    payload["draft"] = {
        "status": "UNAVAILABLE",
        "unavailable_reason": "Draft ended before completion: repeated voluntary departure",
    }
    penalty = FinalResult.model_validate(payload)
    assert await database.recorder.submit(penalty) == "STORED"
    assert await database.recorder.submit(penalty) == "ALREADY_STORED"
    assert await database.history.details(PLAYER_A, penalty.match_id) == penalty.canonical_payload()
    assert (await database.statistics.stats(PLAYER_A))["losses"] == 1
    assert (await database.statistics.stats(PLAYER_A))["matches"] == 1
    assert (await database.statistics.stats(PLAYER_B))["wins"] == 1
    assert (await row_counts(database))["draft_actions"] == 0
    assert (await row_counts(database))["draft_placements"] == 0


async def test_conflicting_repeat_preserves_original_history(database):
    match = result()
    await database.recorder.submit(match)
    conflicting = match.model_dump(mode="json")
    conflicting["reason"] = "RESIGNATION"
    with pytest.raises(ResultConflict):
        await database.recorder.submit(FinalResult.model_validate(conflicting))
    assert await database.history.details(PLAYER_A, match.match_id) == match.canonical_payload()
    assert (await database.statistics.stats(PLAYER_A))["matches"] == 1


async def test_concurrent_identical_submissions_have_one_effect(database):
    match = result(complete=True)
    statuses = await asyncio.wait_for(
        asyncio.gather(*(database.recorder.submit(match) for _ in range(12))),
        timeout=15,
    )
    assert statuses.count("STORED") == 1
    assert statuses.count("ALREADY_STORED") == 11
    assert await row_counts(database) == {
        "matches": 1,
        "match_players": 2,
        "draft_actions": 16,
        "draft_placements": 10,
        "player_stats": 2,
    }
    assert (await database.statistics.stats(PLAYER_A))["wins"] == 1


async def test_concurrent_conflicting_submissions_choose_one_immutable_fact(database):
    original = result()
    alternate = original.model_dump(mode="json")
    alternate["reason"] = "RESIGNATION"
    alternate = FinalResult.model_validate(alternate)
    responses = await asyncio.wait_for(
        asyncio.gather(
            database.recorder.submit(original),
            database.recorder.submit(alternate),
            return_exceptions=True,
        ),
        timeout=15,
    )
    assert responses.count("STORED") == 1
    assert sum(isinstance(response, ResultConflict) for response in responses) == 1
    stored = await database.history.details(PLAYER_A, original.match_id)
    assert stored in (original.canonical_payload(), alternate.canonical_payload())
    assert (await database.statistics.stats(PLAYER_A))["wins"] == 1


async def test_concurrent_matches_update_shared_players_without_lost_counts(database):
    matches = [result(reverse=bool(index % 2)) for index in range(12)]
    statuses = await asyncio.wait_for(
        asyncio.gather(*(database.recorder.submit(match) for match in matches)),
        timeout=15,
    )
    assert statuses == ["STORED"] * 12
    for player_id in (PLAYER_A, PLAYER_B):
        stats = await database.statistics.stats(player_id)
        assert (stats["matches"], stats["wins"], stats["losses"], stats["draws"]) == (12, 6, 6, 0)
        assert stats["win_rate"] == 0.5


async def test_unknown_player_rolls_back_inserted_match(database):
    payload = result().model_dump(mode="json")
    payload["players"][1]["player_id"] = str(uuid4())
    with pytest.raises(UnknownPlayer):
        await database.recorder.submit(FinalResult.model_validate(payload))
    assert not any((await row_counts(database)).values())


async def test_failure_after_first_stat_update_rolls_back_all_new_facts(database, monkeypatch):
    # Preserve an existing committed match, then fail halfway through a new complete draft.
    baseline = result()
    await database.recorder.submit(baseline)
    before = await row_counts(database)
    before_stats = {
        player_id: await database.statistics.stats(player_id) for player_id in (PLAYER_A, PLAYER_B)
    }
    original = updates.apply_player_outcome
    calls = 0

    async def fail_second(session, player):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("Injected failure after first SQL stats increment")
        await original(session, player)

    monkeypatch.setattr(updates, "apply_player_outcome", fail_second)
    failed_match = result(complete=True)
    with pytest.raises(RuntimeError, match="Injected failure"):
        await database.recorder.submit(failed_match)
    assert calls == 2
    assert await row_counts(database) == before
    assert await database.history.details(PLAYER_A, failed_match.match_id) is None
    for player_id, stats in before_stats.items():
        assert await database.statistics.stats(player_id) == stats


async def test_complete_draft_preserves_order_and_placements(database):
    match = result(complete=True)
    await database.recorder.submit(match)
    async with database.sessions() as session:
        actions = (
            await session.scalars(
                select(DraftAction)
                .where(DraftAction.match_id == match.match_id)
                .order_by(DraftAction.action_index)
            )
        ).all()
        assert [
            (a.action_index, a.side, a.kind, a.hero_id, a.automatic, a.elapsed_ns) for a in actions
        ] == [
            (a.index, a.side, a.kind, a.hero_id, a.automatic, a.elapsed_ns)
            for a in match.draft.actions
        ]
        placements = (
            await session.scalars(
                select(DraftPlacement).where(DraftPlacement.match_id == match.match_id)
            )
        ).all()
        assert {(p.side, p.hero_id, p.x, p.y) for p in placements} == {
            (lineup.side, hero.hero_id, hero.x, hero.y)
            for lineup in match.draft.lineups
            for hero in lineup.heroes
        }


async def test_history_details_and_statistics_are_scoped_to_participant(database):
    first, second = result(), result(draw=True)
    await database.recorder.submit(first)
    await database.recorder.submit(second)
    assert await database.history.history(OUTSIDER, 20, 0) == []
    assert await database.history.details(OUTSIDER, first.match_id) is None
    assert (await database.statistics.stats(OUTSIDER))["matches"] == 0
    assert await database.history.details(PLAYER_A, uuid4()) is None
    history = await database.history.history(PLAYER_A, 1, 0)
    next_page = await database.history.history(PLAYER_A, 1, 1)
    assert len(history) == len(next_page) == 1
    assert history[0]["match_id"] != next_page[0]["match_id"]
    assert {history[0]["match_id"], next_page[0]["match_id"]} == {
        str(first.match_id),
        str(second.match_id),
    }
    stats = await database.statistics.stats(PLAYER_A)
    assert (stats["matches"], stats["wins"], stats["draws"], stats["win_rate"]) == (2, 1, 1, 0.5)


@pytest.mark.parametrize(
    "version", ["match-draft-v2", "match-draft-v3", "match-draft-v4", "match-draft-v5"]
)
async def test_redelivery_preserves_draft_and_counts_once(database, version):
    match = FinalResult.model_validate(complete_payload(version))
    assert await database.recorder.submit(match) == "STORED"
    assert await database.recorder.submit(match) == "ALREADY_STORED"
    assert await database.history.details(PLAYER_A, match.match_id) == match.canonical_payload()
    for player in (PLAYER_A, PLAYER_B):
        assert (await database.statistics.stats(player))["matches"] == 1
