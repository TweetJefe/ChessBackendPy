"""Semantic acceptance tests for immutable facts, not transport implementation."""

from copy import deepcopy
from uuid import UUID

import pytest
from pydantic import ValidationError

from cg_backend.matches.result import FinalResult
from tests.support.results import complete_payload, valid_payload


def test_valid_result_is_immutable_and_normalizes_timestamp():
    model = FinalResult.model_validate(valid_payload())
    assert model.match_id == UUID("5fdd247e-5028-467a-bb19-acacb9685a3f")
    assert model.canonical_payload()["finished_at"] == "2026-12-01T10:05:00.000000Z"
    with pytest.raises(ValidationError):
        model.players[0].outcome = "LOSS"


@pytest.mark.parametrize("rules_version", ["match-draft-v1", "match-draft-v2"])
def test_complete_draft_matches_actual_catalog_rules_and_starting_squares(rules_version):
    model = FinalResult.model_validate(complete_payload(rules_version))
    assert len(model.draft.actions) == 16
    assert len(model.draft.lineups[0].heroes) == 5


def test_semantic_canonicalization_ignores_set_order_and_time_offset():
    original = complete_payload()
    repeated = deepcopy(original)
    repeated["players"].reverse()
    repeated["draft"]["lineups"].reverse()
    for lineup in repeated["draft"]["lineups"]:
        lineup["heroes"].reverse()
    repeated["finished_at"] = "2026-12-01T11:05:00+01:00"
    assert (
        FinalResult.model_validate(original).fingerprint()
        == FinalResult.model_validate(repeated).fingerprint()
    )


def test_semantic_change_changes_fingerprint():
    original = valid_payload()
    changed = deepcopy(original)
    changed["reason"] = "RESIGNATION"
    assert (
        FinalResult.model_validate(original).fingerprint()
        != FinalResult.model_validate(changed).fingerprint()
    )


@pytest.mark.parametrize(
    "reason",
    [
        "STALEMATE",
        "INSUFFICIENT_MATERIAL",
        "FIVEFOLD_REPETITION",
        "SEVENTY_FIVE_MOVE_RULE",
        "TIMEOUT_DRAW",
        "RESIGNATION_DRAW",
    ],
)
def test_draw_reasons_require_draw_outcomes(reason):
    payload = valid_payload()
    payload["reason"] = reason
    with pytest.raises(ValidationError):
        FinalResult.model_validate(payload)
    payload["winner"] = None
    for player in payload["players"]:
        player["outcome"] = "DRAW"
    FinalResult.model_validate(payload)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p["players"][1].update(player_id=p["players"][0]["player_id"]),
        lambda p: p["players"][1].update(side="WHITE"),
        lambda p: p["players"][0].update(outcome="LOSS"),
        lambda p: p.update(winner=None),
        lambda p: p.update(reason="UNKNOWN"),
        lambda p: p.update(started_at="2026-12-02T00:00:00Z"),
        lambda p: p.update(finished_at="2026-12-01T10:05:00"),
        lambda p: p["clock"].update(initial_ms=True),
        lambda p: p["clock"].update(increment_ms=2.5),
        lambda p: p.update(balance_version=""),
        lambda p: p["draft"].update(unavailable_reason=None),
        lambda p: p["draft"].update(status="COMPLETE"),
    ],
)
def test_invalid_facts_are_rejected(mutation):
    payload = valid_payload()
    mutation(payload)
    with pytest.raises(ValidationError):
        FinalResult.model_validate(payload)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.update(rules_version="unknown-v2"),
        lambda p: p.update(catalog_version="unknown-v2"),
        lambda p: p["draft"]["actions"][0].update(index=1),
        lambda p: p["draft"]["actions"][0].update(side="BLACK"),
        lambda p: p["draft"]["actions"][1].update(hero_id=p["draft"]["actions"][0]["hero_id"]),
        lambda p: p["draft"]["actions"][0].update(hero_id="NOT_A_HERO"),
        lambda p: p["draft"]["actions"][0].update(automatic=True),
        lambda p: p["draft"]["actions"][0].update(elapsed_ns=80000000001),
        lambda p: p["draft"]["lineups"][0]["heroes"][0].update(y=4),
        lambda p: p["draft"]["lineups"][0]["heroes"][0].update(hero_id="SHIVA"),
        lambda p: p["draft"].update(unavailable_reason="History lost"),
    ],
)
@pytest.mark.parametrize("rules_version", ["match-draft-v1", "match-draft-v2"])
def test_invalid_complete_draft_is_rejected(mutation, rules_version):
    payload = complete_payload(rules_version)
    mutation(payload)
    with pytest.raises(ValidationError):
        FinalResult.model_validate(payload)


def test_protobuf_decimal_uint64_strings_are_accepted_but_not_float_values():
    payload = valid_payload()
    payload["clock"] = {"initial_ms": "300000", "increment_ms": "0"}
    result = FinalResult.model_validate(payload)
    assert result.clock.increment_ms == 0
    assert result.clock.initial_ms == 300000


@pytest.mark.parametrize(
    ("actual", "claimed"),
    [("match-draft-v1", "match-draft-v2"), ("match-draft-v2", "match-draft-v1")],
)
def test_draft_order_must_match_declared_rules_version(actual, claimed):
    payload = complete_payload(actual)
    payload["rules_version"] = claimed
    with pytest.raises(ValidationError, match="Invalid draft action index/order"):
        FinalResult.model_validate(payload)


def test_new_order_changes_result_fingerprint():
    old = FinalResult.model_validate(complete_payload("match-draft-v1"))
    new = FinalResult.model_validate(complete_payload("match-draft-v2"))
    assert old.fingerprint() != new.fingerprint()
