from fastapi import APIRouter, Depends, Response

from cg_backend.auth.credentials.service import AccountService
from cg_backend.auth.http.dependencies import AuthThrottle, no_store
from cg_backend.auth.schemas import Credentials, RegistrationResponse, TokenResponse


def account_router(service: AccountService, throttle: AuthThrottle) -> APIRouter:
    router = APIRouter()
    limited = [Depends(throttle.check)]

    @router.post(
        "/auth/register", status_code=201, response_model=RegistrationResponse, dependencies=limited
    )
    async def register(body: Credentials, response: Response):
        no_store(response)
        return await service.register(
            body.username, body.password.get_secret_value(), body.device_name
        )

    @router.post("/auth/login", response_model=TokenResponse, dependencies=limited)
    async def login(body: Credentials, response: Response):
        no_store(response)
        return await service.login(
            body.username, body.password.get_secret_value(), body.device_name
        )

    return router
