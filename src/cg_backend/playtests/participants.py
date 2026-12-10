from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import normalize_username
from cg_backend.auth.orm import AuthCredential
from cg_backend.players.models import Player
from cg_backend.playtests.client import PlaytestError


class PlaytestParticipants:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions

    async def reserve(self, player_id: UUID, username: str):
        username = normalize_username(username)
        try:
            async with self.sessions() as session, session.begin():
                await session.execute(
                    insert(Player)
                    .values(player_id=player_id)
                    .on_conflict_do_nothing(index_elements=["player_id"])
                )
                await session.execute(
                    insert(AuthCredential)
                    .values(
                        player_id=player_id,
                        username=username,
                        password_hash=None,
                    )
                    .on_conflict_do_nothing(index_elements=["player_id"])
                )
                credential = await session.scalar(
                    select(AuthCredential)
                    .where(
                        AuthCredential.player_id == player_id,
                    )
                    .with_for_update()
                )
                if credential.password_hash is not None or credential.recovery_key_hash is not None:
                    raise PlaytestError("username_unavailable", 409)
                if credential.username != username:
                    # Разрешаем выбрать ник старым техническим профилям раннего прототипа.
                    if not credential.username.startswith("pt_"):
                        raise PlaytestError("username_unavailable", 409)
                    credential.username = username
        except IntegrityError as error:
            constraint = getattr(getattr(error.orig, "__cause__", None), "constraint_name", None)
            if constraint == "uq_auth_username":
                raise PlaytestError("username_unavailable", 409) from None
            raise
