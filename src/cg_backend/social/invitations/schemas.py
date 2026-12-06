from datetime import datetime
from typing import Literal
from uuid import UUID

from cg_backend.social.schemas import Direction, Input, Peer


class FriendTarget(Input):
    player_id: UUID


class Invitation(Peer):
    id: UUID
    direction: Direction
    status: Literal["pending", "accepted"]
    expires_at: datetime
