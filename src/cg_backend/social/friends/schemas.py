from typing import Literal
from uuid import UUID

from cg_backend.auth.schemas import Username
from cg_backend.social.schemas import Direction, Input, Peer


class FriendName(Input):
    username: Username


class Friend(Peer):
    status: Literal["online", "away", "offline"]


class FriendRequest(Peer):
    id: UUID
    direction: Direction
