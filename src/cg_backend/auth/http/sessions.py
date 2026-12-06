from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from cg_backend.auth.domain import AuthIdentity
from cg_backend.auth.http.dependencies import AuthThrottle, IdentityDependency, no_store
from cg_backend.auth.schemas import IdentityResponse, RefreshRequest, SessionResponse, TokenResponse
from cg_backend.auth.sessions.refresh import RefreshTokenService
from cg_backend.auth.sessions.service import SessionService


def refresh_router(service: RefreshTokenService, throttle: AuthThrottle) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/auth/refresh", response_model=TokenResponse, dependencies=[Depends(throttle.check)]
    )
    async def refresh(body: RefreshRequest, response: Response):
        no_store(response)
        return await service.refresh(body.refresh_token.get_secret_value())

    return router


def session_router(service: SessionService, identity: IdentityDependency) -> APIRouter:
    router = APIRouter()

    @router.post("/auth/logout", status_code=204)
    async def logout(body: RefreshRequest):
        await service.logout(body.refresh_token.get_secret_value())
        return Response(status_code=204)

    @router.post("/auth/logout-all", status_code=204)
    async def logout_all(account: Annotated[AuthIdentity, Depends(identity)]):
        await service.logout_all(account)
        return Response(status_code=204)

    @router.get("/auth/sessions", response_model=list[SessionResponse])
    async def sessions(response: Response, account: Annotated[AuthIdentity, Depends(identity)]):
        no_store(response)
        return await service.list_sessions(account)

    @router.delete("/auth/sessions/{session_id}", status_code=204)
    async def revoke_session(session_id: UUID, account: Annotated[AuthIdentity, Depends(identity)]):
        await service.revoke_session(account, session_id)
        return Response(status_code=204)

    @router.get("/me", response_model=IdentityResponse)
    async def me(account: Annotated[AuthIdentity, Depends(identity)]):
        return account

    return router
