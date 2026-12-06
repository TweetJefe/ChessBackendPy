"""Validated immutable match result accepted from the game server."""

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BeforeValidator, Field, field_validator, model_validator

from .draft import Draft, validate_draft
from .types import FrozenModel, Nonempty, Side, Unsigned, parse_integer


class Outcome(StrEnum):
    WIN = "WIN"
    LOSS = "LOSS"
    DRAW = "DRAW"


class Reason(StrEnum):
    CHECKMATE = "CHECKMATE"
    RESIGNATION = "RESIGNATION"
    TIMEOUT = "TIMEOUT"
    STALEMATE = "STALEMATE"
    INSUFFICIENT_MATERIAL = "INSUFFICIENT_MATERIAL"
    FIVEFOLD_REPETITION = "FIVEFOLD_REPETITION"
    SEVENTY_FIVE_MOVE_RULE = "SEVENTY_FIVE_MOVE_RULE"
    TIMEOUT_DRAW = "TIMEOUT_DRAW"
    RESIGNATION_DRAW = "RESIGNATION_DRAW"


class Participant(FrozenModel):
    player_id: UUID
    side: Side
    outcome: Outcome


class ClockSettings(FrozenModel):
    initial_ms: Unsigned = Field(gt=0)
    increment_ms: Unsigned


class FinalResult(FrozenModel):
    match_id: UUID
    schema_version: Annotated[Literal[1], BeforeValidator(parse_integer)]
    mode: Literal["MOBA"]
    players: tuple[Participant, ...] = Field(min_length=2, max_length=2)
    winner: Side | None = None
    reason: Reason
    started_at: datetime
    finished_at: datetime
    clock: ClockSettings
    rules_version: Nonempty
    catalog_version: Nonempty
    balance_version: Nonempty
    draft: Draft

    @field_validator("started_at", "finished_at")
    @classmethod
    def utc_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Match timestamps require an explicit UTC offset")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def consistent_facts(self) -> Self:
        if {p.side for p in self.players} != set(Side):
            raise ValueError("Exactly one WHITE and one BLACK participant are required")
        if len({p.player_id for p in self.players}) != 2:
            raise ValueError("A player cannot play against itself")
        if self.finished_at < self.started_at:
            raise ValueError("Match finishes before it starts")
        decisive = self.reason in {Reason.CHECKMATE, Reason.RESIGNATION, Reason.TIMEOUT}
        if decisive != (self.winner is not None):
            raise ValueError("Winner contradicts the termination reason")
        for player in self.players:
            expected = (
                Outcome.DRAW
                if self.winner is None
                else (Outcome.WIN if player.side == self.winner else Outcome.LOSS)
            )
            if player.outcome != expected:
                raise ValueError("Participant outcome contradicts the winner")
        validate_draft(self.draft, self.rules_version, self.catalog_version)
        return self

    def canonical_payload(self) -> dict[str, Any]:
        """Normalize unordered sets and database timestamp precision before comparison."""
        payload = self.model_dump(mode="json")
        for field in ("started_at", "finished_at"):
            payload[field] = (
                getattr(self, field).isoformat(timespec="microseconds").replace("+00:00", "Z")
            )
        payload["players"].sort(key=lambda player: player["side"])
        payload["draft"]["lineups"].sort(key=lambda lineup: lineup["side"])
        for lineup in payload["draft"]["lineups"]:
            lineup["heroes"].sort(key=lambda hero: hero["hero_id"])
        return payload

    def fingerprint(self) -> str:
        canonical = json.dumps(self.canonical_payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()
