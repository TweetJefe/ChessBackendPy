from copy import deepcopy
from uuid import uuid4

from cg_backend.matches.draft import CATALOG, QUOTAS
from cg_backend.matches.result import FinalResult
from tests.support.database import PLAYER_A, PLAYER_B


def valid_payload() -> dict:
    return {
        "match_id": "5fdd247e-5028-467a-bb19-acacb9685a3f",
        "schema_version": 1,
        "mode": "MOBA",
        "players": [
            {
                "player_id": "11111111-1111-4111-8111-111111111111",
                "side": "WHITE",
                "outcome": "WIN",
            },
            {
                "player_id": "22222222-2222-4222-8222-222222222222",
                "side": "BLACK",
                "outcome": "LOSS",
            },
        ],
        "winner": "WHITE",
        "reason": "CHECKMATE",
        "started_at": "2026-12-01T10:00:00Z",
        "finished_at": "2026-12-01T10:05:00Z",
        "clock": {"initial_ms": 300000, "increment_ms": 2000},
        "rules_version": "match-draft-v1",
        "catalog_version": "java-86d2dba",
        "balance_version": "baseline-86d2dba",
        "draft": {
            "status": "UNAVAILABLE",
            "unavailable_reason": "Legacy archive has no transcript",
        },
    }


def complete_payload(version="match-draft-v1") -> dict:
    # Независимый эталон из контракта онлайн-драфта игрового сервера.
    steps = {
        "match-draft-v1": "WB BB BP WP WP BP BB WB WP BP BP WP WB BB WP BP",
        "match-draft-v2": "WB BB BP WP BB WB WP BP BP WP WB BB WP BP BP WP",
        "match-draft-v3": "BB WB BP WP BB WB WP BP BP WP WB BB WP BP BP WP",
        "match-draft-v4": "BB WB BP WP BB WB WP BP BP WP BB WB BP WP WP BP",
        "match-draft-v5": "BB WB BP WP WB BB WP BP BP WP BB WB BP WP WP BP",
    }[version].split()
    payload = valid_payload()
    payload["rules_version"] = version
    used = set()
    picks = {"WHITE": [], "BLACK": []}
    actions = []
    for index, (color, action) in enumerate(steps):
        side = {"W": "WHITE", "B": "BLACK"}[color]
        kind = {"B": "BAN", "P": "PICK"}[action]
        for hero, role in CATALOG.items():
            if hero in used:
                continue
            candidate_used = used | {hero}
            candidate_picks = deepcopy(picks)
            if kind == "PICK":
                candidate_picks[side].append(hero)
            feasible = True
            for needed_role, quota in QUOTAS.items():
                counts = [
                    sum(CATALOG[h] == needed_role for h in values)
                    for values in candidate_picks.values()
                ]
                available = sum(
                    r == needed_role and h not in candidate_used for h, r in CATALOG.items()
                )
                if any(c > quota for c in counts) or available < sum(quota - c for c in counts):
                    feasible = False
                    break
            if feasible:
                used, picks = candidate_used, candidate_picks
                actions.append(
                    {
                        "index": index,
                        "side": side,
                        "kind": kind,
                        "hero_id": hero,
                        "automatic": False,
                        "elapsed_ns": 1000000,
                    }
                )
                break
        else:
            raise AssertionError("Cannot construct fixture draft")
    lineups = []
    for side, heroes in picks.items():
        placements = []
        pawn_column = 0
        for hero in heroes:
            role = CATALOG[hero]
            x = pawn_column if role == "PAWN" else {"ROOK": 0, "KNIGHT": 1, "BISHOP": 2}[role]
            if role == "PAWN":
                pawn_column += 1
            y = (1 if side == "WHITE" else 6) if role == "PAWN" else (0 if side == "WHITE" else 7)
            placements.append({"hero_id": hero, "x": x, "y": y})
        lineups.append({"side": side, "heroes": placements})
    payload["draft"] = {"status": "COMPLETE", "actions": actions, "lineups": lineups}
    return payload


def result(*, complete=False, reverse=False, draw=False):
    payload = complete_payload() if complete else valid_payload()
    payload["match_id"] = str(uuid4())
    if reverse:
        payload["players"][0]["player_id"] = str(PLAYER_B)
        payload["players"][1]["player_id"] = str(PLAYER_A)
    if draw:
        payload["winner"] = None
        payload["reason"] = "STALEMATE"
        for participant in payload["players"]:
            participant["outcome"] = "DRAW"
    return FinalResult.model_validate(payload)
