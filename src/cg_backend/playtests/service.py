from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cg_backend.auth.domain import normalize_device_name, normalize_username
from cg_backend.auth.orm import AuthCredential
from cg_backend.auth.sessions.issuance import SessionIssuer
from cg_backend.players.models import Player
from cg_backend.playtests.client import PlaytestClient, PlaytestError
from cg_backend.playtests.models import PlaytestAccount


class PlaytestSignIn:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        issuer: SessionIssuer,
        client: PlaytestClient,
    ):
        self.sessions, self.issuer, self.client = sessions, issuer, client

    async def sign_in(self, code: str, attempt_secret: str, device_name: str | None = None):
        device_name = normalize_device_name(device_name)
        grant = await self.client.redeem(code, attempt_secret)
        if grant.ends_at <= datetime.now(UTC):
            raise PlaytestError("playtest_ended", 403)
        username = normalize_username(grant.username) if grant.username else None
        async with self.sessions() as session, session.begin():
            # Upsert сериализует параллельные входы одного участника на ключе PostgreSQL.
            await session.execute(
                insert(Player)
                .values(player_id=grant.player_id)
                .on_conflict_do_nothing(index_elements=["player_id"])
            )
            await session.execute(
                insert(AuthCredential)
                .values(
                    player_id=grant.player_id,
                    username=username or "pt_" + uuid4().hex[:29],
                    password_hash=None,
                )
                .on_conflict_do_nothing(index_elements=["player_id"])
            )
            await session.execute(
                insert(PlaytestAccount)
                .values(
                    player_id=grant.player_id,
                    playtest_id=grant.playtest_id,
                    ends_at=grant.ends_at,
                )
                .on_conflict_do_nothing(index_elements=["player_id", "playtest_id"])
            )
            credential = await session.scalar(
                select(AuthCredential)
                .where(
                    AuthCredential.player_id == grant.player_id,
                )
                .with_for_update()
            )
            account = await session.get(PlaytestAccount, (grant.player_id, grant.playtest_id))
            if (
                credential.password_hash is not None
                or account.playtest_id != grant.playtest_id
                or account.ends_at != grant.ends_at
                or (username is not None and credential.username != username)
            ):
                raise PlaytestError("playtest_unavailable", 503)
            return await self.issuer.issue(
                session, credential, device_name, expires_at=grant.ends_at
            )
