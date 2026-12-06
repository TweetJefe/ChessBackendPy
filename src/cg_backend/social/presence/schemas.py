from typing import Literal

from cg_backend.social.schemas import Input


class Heartbeat(Input):
    status: Literal["online", "away"]
