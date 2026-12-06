from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Peer(BaseModel):
    player_id: UUID
    username: str


Direction = Literal["incoming", "outgoing"]
