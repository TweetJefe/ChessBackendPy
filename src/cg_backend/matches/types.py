from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def parse_integer(value: Any) -> int:
    # Protobuf JSON encodes uint64 as decimal strings. Reject bools and floats.
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError("Expected an integer")


Unsigned = Annotated[int, BeforeValidator(parse_integer), Field(ge=0, le=2**63 - 1)]
Nonempty = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^\S+$")]


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Side(StrEnum):
    WHITE = "WHITE"
    BLACK = "BLACK"
