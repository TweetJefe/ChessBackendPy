from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .queries import MatchHistory


def create_history_router(
    service: MatchHistory, player_identity: Callable[[Request], Awaitable[UUID]]
) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/me/matches")
    async def history(
        player_id: Annotated[UUID, Depends(player_identity)],
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ):
        return await service.history(player_id, limit=limit, offset=offset)

    @router.get("/v1/me/matches/{match_id}")
    async def details(match_id: UUID, player_id: Annotated[UUID, Depends(player_identity)]):
        match = await service.details(player_id, match_id)
        if match is None:
            raise HTTPException(status_code=404, detail="Match not found")
        return match

    return router
