import hmac
from uuid import UUID

from fastapi import HTTPException, Request

from cg_backend.auth.http import AUTH_HEADERS, bearer_token
from cg_backend.auth.sessions.identity import SessionAuthenticator
from cg_backend.config import Settings


def player_identity_dependency(settings: Settings, authenticator: SessionAuthenticator | None):
    async def player_identity(request: Request) -> UUID:
        supplied = bearer_token(request)
        if settings.allow_legacy_player_tokens and settings.allow_insecure_local:
            for token, player_id in settings.player_tokens.items():
                if hmac.compare_digest(supplied.encode(), token.encode()):
                    return player_id
        if authenticator is not None:
            return (await authenticator.authenticate(supplied)).player_id
        raise HTTPException(
            status_code=401,
            detail="Player authentication required",
            headers=AUTH_HEADERS,
        )

    return player_identity
