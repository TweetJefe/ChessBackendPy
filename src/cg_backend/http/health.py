from collections.abc import Awaitable, Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse


def health_router(readiness: Callable[[], Awaitable[bool]]) -> APIRouter:
    router = APIRouter()

    @router.get("/health/live")
    async def live():
        return {"status": "ok"}

    @router.get("/health/ready")
    async def ready():
        try:
            healthy = await readiness()
        except Exception:
            healthy = False
        return JSONResponse(
            status_code=200 if healthy else 503,
            content={"status": "ready" if healthy else "not_ready"},
        )

    return router
