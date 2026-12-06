"""JWT-account-only game ticket endpoint."""

from datetime import datetime
from typing import Annotated, Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from cg_backend.auth.domain import AuthIdentity
from cg_backend.auth.http.dependencies import AUTH_HEADERS, bearer_token, no_store
from cg_backend.auth.sessions.identity import SessionAuthenticator
from cg_backend.game_access.tickets.issuer import GameTicketService


class TicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["MOBA"] = "MOBA"


class TicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    ticket: str = Field(repr=False)
    expires_at: datetime
    server_url: str
    player_id: UUID


class SandboxTicketRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InviteAuthorizer(Protocol):
    async def authorize_invite(
        self, account: AuthIdentity, invite_id: UUID
    ) -> tuple[UUID, UUID, datetime]: ...


def create_game_access_router(
    authenticator: SessionAuthenticator | None,
    service: GameTicketService | None,
    invitations: InviteAuthorizer | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/v1/game-access", tags=["Game access"])

    async def identity(request: Request) -> AuthIdentity:
        token = bearer_token(request)
        if authenticator is None:
            raise HTTPException(401, "Player authentication required", headers=AUTH_HEADERS)
        return await authenticator.authenticate(token)

    @router.post("/ticket", response_model=TicketResponse)
    async def ticket(
        response: Response,
        account: Annotated[AuthIdentity, Depends(identity)],
        body: TicketRequest | None = None,
    ):
        if service is None:
            raise HTTPException(
                503, "Game access temporarily unavailable", headers={"Cache-Control": "no-store"}
            )
        no_store(response)
        return service.issue(account)

    @router.post("/sandbox/ticket", response_model=TicketResponse)
    async def sandbox_ticket(
        response: Response,
        account: Annotated[AuthIdentity, Depends(identity)],
        body: SandboxTicketRequest | None = None,
    ):
        if service is None:
            raise HTTPException(
                503, "Sandbox temporarily unavailable", headers={"Cache-Control": "no-store"}
            )
        no_store(response)
        return service.issue(account, mode="SANDBOX")

    @router.post("/invites/{invite_id}/ticket", response_model=TicketResponse)
    async def invited_ticket(
        invite_id: UUID, response: Response, account: Annotated[AuthIdentity, Depends(identity)]
    ):
        if service is None or invitations is None:
            raise HTTPException(503, "Invitations temporarily unavailable")
        sender, recipient, deadline = await invitations.authorize_invite(account, invite_id)
        if account.player_id not in {sender, recipient}:
            raise HTTPException(404, "Invitation not found")
        no_store(response)
        peer = recipient if sender == account.player_id else sender
        return service.issue(account, invite_id=invite_id, peer_id=peer, join_until=deadline)

    return router
