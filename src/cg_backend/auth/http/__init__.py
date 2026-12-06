from fastapi import APIRouter

from cg_backend.auth.application import AuthServices
from cg_backend.auth.http.accounts import account_router
from cg_backend.auth.http.dependencies import (
    AUTH_HEADERS,
    AuthThrottle,
    IdentityDependency,
    authentication_dependency,
    bearer_token,
)
from cg_backend.auth.http.recovery import recovery_router
from cg_backend.auth.http.sessions import refresh_router, session_router

__all__ = ["AUTH_HEADERS", "authentication_dependency", "bearer_token", "create_auth_router"]


def create_auth_router(services: AuthServices, identity: IdentityDependency) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["Authentication"])
    throttle = AuthThrottle()
    router.include_router(account_router(services.accounts, throttle))
    router.include_router(refresh_router(services.tokens, throttle))
    router.include_router(recovery_router(services.recovery, identity, throttle))
    router.include_router(session_router(services.sessions, identity))
    return router
