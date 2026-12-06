from typing import Annotated

from fastapi import APIRouter, Depends, Response

from cg_backend.auth.domain import AuthIdentity
from cg_backend.auth.http.dependencies import AuthThrottle, IdentityDependency, no_store
from cg_backend.auth.recovery.service import AccountRecovery
from cg_backend.auth.schemas import RecoveryKeyRequest, RecoveryKeyResponse, RecoveryRequest


def recovery_router(
    service: AccountRecovery, identity: IdentityDependency, throttle: AuthThrottle
) -> APIRouter:
    router = APIRouter()
    limited = [Depends(throttle.check)]

    @router.post("/auth/recover", response_model=RecoveryKeyResponse, dependencies=limited)
    async def recover(body: RecoveryRequest, response: Response):
        no_store(response)
        key = await service.recover(
            body.username,
            body.recovery_key.get_secret_value(),
            body.new_password.get_secret_value(),
        )
        return RecoveryKeyResponse(recovery_key=key)

    @router.post("/auth/recovery-key", response_model=RecoveryKeyResponse, dependencies=limited)
    async def replace_recovery_key(
        body: RecoveryKeyRequest,
        response: Response,
        account: Annotated[AuthIdentity, Depends(identity)],
    ):
        no_store(response)
        key = await service.replace_recovery_key(account, body.current_password.get_secret_value())
        return RecoveryKeyResponse(recovery_key=key)

    return router
