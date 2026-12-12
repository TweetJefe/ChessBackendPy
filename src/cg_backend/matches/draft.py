"""Draft facts and validation for the supported game-server catalog."""

from typing import Literal, Self

from pydantic import Field, model_validator

from .types import FrozenModel, Nonempty, Side, Unsigned


class DraftAction(FrozenModel):
    index: Unsigned = Field(le=15)
    side: Side
    kind: Literal["BAN", "PICK"]
    hero_id: Nonempty
    automatic: bool = Field(strict=True)
    elapsed_ns: Unsigned


class Placement(FrozenModel):
    hero_id: Nonempty
    # x is column/file; y is row/rank, both zero-based from White's side.
    x: Unsigned = Field(le=7)
    y: Unsigned = Field(le=7)


class Lineup(FrozenModel):
    side: Side
    heroes: tuple[Placement, ...] = Field(min_length=5, max_length=5)


class Draft(FrozenModel):
    status: Literal["COMPLETE", "UNAVAILABLE"]
    unavailable_reason: str | None = Field(default=None, min_length=1, max_length=512)
    actions: tuple[DraftAction, ...] = Field(default=(), max_length=16)
    lineups: tuple[Lineup, ...] = Field(default=(), max_length=2)

    @model_validator(mode="after")
    def explicit_availability(self) -> Self:
        if self.status == "UNAVAILABLE":
            if not self.unavailable_reason or not self.unavailable_reason.strip():
                raise ValueError("UNAVAILABLE draft requires an explicit reason")
            if self.actions or self.lineups:
                raise ValueError("Unavailable history cannot contain invented draft facts")
        elif (
            self.unavailable_reason is not None or len(self.actions) != 16 or len(self.lineups) != 2
        ):
            raise ValueError("COMPLETE draft requires 16 actions and two lineups")
        return self


# Source: ChessGameServerPy/packages/game_core/src/mobachess_core/draft/{catalog,session}.py
CATALOG = {
    "PUDGE": "ROOK",
    "LUMESHARD": "BISHOP",
    "BOUNTY_CROW": "PAWN",
    "BOLOTNIK": "KNIGHT",
    "IZBA": "ROOK",
    "GINSENG": "BISHOP",
    "FAUN": "KNIGHT",
    "ARES": "BISHOP",
    "CLOWNGANGER": "KNIGHT",
    "MOLEMINER": "PAWN",
    "ZEUS": "ROOK",
    "CHRONOMLIN": "PAWN",
    "KIKIMORA": "BISHOP",
    "SUN_WUKONG": "PAWN",
    "STRIX": "PAWN",
    "PHOENIX": "KNIGHT",
    "LESHY": "PAWN",
    "SHIVA": "ROOK",
}
QUOTAS = {"PAWN": 2, "BISHOP": 1, "KNIGHT": 1, "ROOK": 1}
DRAFT_ORDER_V1 = (
    ("WHITE", "BAN"),
    ("BLACK", "BAN"),
    ("BLACK", "PICK"),
    ("WHITE", "PICK"),
    ("WHITE", "PICK"),
    ("BLACK", "PICK"),
    ("BLACK", "BAN"),
    ("WHITE", "BAN"),
    ("WHITE", "PICK"),
    ("BLACK", "PICK"),
    ("BLACK", "PICK"),
    ("WHITE", "PICK"),
    ("WHITE", "BAN"),
    ("BLACK", "BAN"),
    ("WHITE", "PICK"),
    ("BLACK", "PICK"),
)

DRAFT_ORDER_V2 = (
    ("WHITE", "BAN"),
    ("BLACK", "BAN"),
    ("BLACK", "PICK"),
    ("WHITE", "PICK"),
    ("BLACK", "BAN"),
    ("WHITE", "BAN"),
    ("WHITE", "PICK"),
    ("BLACK", "PICK"),
    ("BLACK", "PICK"),
    ("WHITE", "PICK"),
    ("WHITE", "BAN"),
    ("BLACK", "BAN"),
    ("WHITE", "PICK"),
    ("BLACK", "PICK"),
    ("BLACK", "PICK"),
    ("WHITE", "PICK"),
)
DRAFT_ORDER_V3 = (("BLACK", "BAN"), ("WHITE", "BAN"), *DRAFT_ORDER_V2[2:])
DRAFT_ORDER_V4 = (
    *DRAFT_ORDER_V3[:10],
    ("BLACK", "BAN"),
    ("WHITE", "BAN"),
    ("BLACK", "PICK"),
    ("WHITE", "PICK"),
    ("WHITE", "PICK"),
    ("BLACK", "PICK"),
)
DRAFT_ORDER_V5 = (
    *DRAFT_ORDER_V4[:4],
    ("WHITE", "BAN"),
    ("BLACK", "BAN"),
    *DRAFT_ORDER_V4[6:],
)
DRAFT_ORDERS = {
    ("match-draft-v1", "java-86d2dba"): DRAFT_ORDER_V1,
    ("match-draft-v2", "java-86d2dba"): DRAFT_ORDER_V2,
    ("match-draft-v3", "java-86d2dba"): DRAFT_ORDER_V3,
    ("match-draft-v4", "java-86d2dba"): DRAFT_ORDER_V4,
    ("match-draft-v5", "java-86d2dba"): DRAFT_ORDER_V5,
}


def validate_draft(draft: Draft, rules: str, catalog: str) -> None:
    if draft.status == "UNAVAILABLE":
        return
    order = DRAFT_ORDERS.get((rules, catalog))
    if order is None:
        raise ValueError("Unsupported complete draft rules/catalog version")
    used: set[str] = set()
    picks: dict[Side, list[str]] = {side: [] for side in Side}
    reserve = dict.fromkeys(Side, 60_000_000_000)
    for index, (action, expected) in enumerate(zip(draft.actions, order, strict=True)):
        if action.index != index or (action.side, action.kind) != expected:
            raise ValueError("Invalid draft action index/order")
        if action.hero_id not in CATALOG or action.hero_id in used:
            raise ValueError("Unknown, previously picked or banned hero")
        used.add(action.hero_id)
        if action.kind == "PICK":
            picks[action.side].append(action.hero_id)
        for role, quota in QUOTAS.items():
            selected = [sum(CATALOG[h] == role for h in picks[side]) for side in Side]
            remaining = sum(kind == role and hero not in used for hero, kind in CATALOG.items())
            if any(count > quota for count in selected) or remaining < sum(
                quota - count for count in selected
            ):
                raise ValueError("Draft action violates quotas or makes completion impossible")
        budget = 20_000_000_000 + reserve[action.side]
        if (action.elapsed_ns >= budget and not action.automatic) or (
            action.automatic and action.elapsed_ns != budget
        ):
            raise ValueError("Draft elapsed time does not match the available clock budget")
        reserve[action.side] -= max(0, action.elapsed_ns - 20_000_000_000)
    if {lineup.side for lineup in draft.lineups} != set(Side):
        raise ValueError("Draft requires one lineup per side")
    occupied: set[tuple[int, int]] = set()
    for lineup in draft.lineups:
        if sorted(hero.hero_id for hero in lineup.heroes) != sorted(picks[lineup.side]):
            raise ValueError("Final lineup differs from the accepted picks")
        for placement in lineup.heroes:
            role = CATALOG[placement.hero_id]
            row = (
                (1 if lineup.side == Side.WHITE else 6)
                if role == "PAWN"
                else (0 if lineup.side == Side.WHITE else 7)
            )
            columns = {"PAWN": range(8), "ROOK": (0, 7), "KNIGHT": (1, 6), "BISHOP": (2, 5)}
            if placement.y != row or placement.x not in columns[role]:
                raise ValueError("Hero is outside its legal starting squares")
            square = placement.x, placement.y
            if square in occupied:
                raise ValueError("Two heroes occupy one starting square")
            occupied.add(square)
