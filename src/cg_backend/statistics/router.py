from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from .queries import PlayerStatistics


def create_statistics_router(
    service: PlayerStatistics, player_identity: Callable[[Request], Awaitable[UUID]]
) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/me/stats")
    async def stats(player_id: Annotated[UUID, Depends(player_identity)]):
        return await service.stats(player_id)

    return router
