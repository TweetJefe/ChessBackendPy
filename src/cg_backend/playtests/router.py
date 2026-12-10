import hmac
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from cg_backend.auth.domain import normalize_device_name
from cg_backend.auth.http.dependencies import AuthThrottle, no_store
from cg_backend.auth.schemas import TokenResponse
from cg_backend.playtests.participants import PlaytestParticipants
from cg_backend.playtests.service import PlaytestSignIn


class ParticipantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    player_id: UUID
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")


class PlaytestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SecretStr = Field(min_length=34, max_length=80, repr=False)
    attempt_secret: SecretStr = Field(min_length=43, max_length=43, repr=False)
    device_name: str | None = Field(default=None, min_length=1, max_length=80)


def create_playtest_router(
    service: PlaytestSignIn,
    *,
    participants: PlaytestParticipants | None = None,
    api_token: str | None = None,
):
    router = APIRouter(prefix="/v1/auth", tags=["Playtests"])
    throttle = AuthThrottle()

    def internal(request: Request):
        values = request.headers.getlist("authorization")
        if (
            api_token is None
            or len(values) != 1
            or not values[0].isascii()
            or not hmac.compare_digest(values[0], "Bearer " + api_token)
        ):
            raise HTTPException(401, "Service authentication required")

    if participants is not None:

        @router.post("/playtest-participant", status_code=204, dependencies=[Depends(internal)])
        async def reserve(body: ParticipantRequest):
            await participants.reserve(body.player_id, body.username)
            return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @router.post("/playtest", response_model=TokenResponse, dependencies=[Depends(throttle.check)])
    async def sign_in(body: PlaytestRequest, response: Response):
        no_store(response)
        return await service.sign_in(
            body.code.get_secret_value(),
            body.attempt_secret.get_secret_value(),
            normalize_device_name(body.device_name),
        )

    return router
