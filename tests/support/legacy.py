from uuid import UUID

from cg_backend.config import Settings

SERVICE_TOKEN = "service-token-" + "s" * 32
PLAYER_TOKEN = "player-token-" + "p" * 32
WHITE = UUID("00000000-0000-0000-0000-000000000001")
BLACK = UUID("00000000-0000-0000-0000-000000000002")
MATCH = UUID("00000000-0000-0000-0000-000000000003")


def legacy_settings(**overrides):
    return Settings(
        **{
            "database_url": "postgresql+asyncpg://user:pass@localhost/test",
            "service_token": SERVICE_TOKEN,
            "player_tokens": {PLAYER_TOKEN: WHITE},
            "allow_insecure_local": True,
            "allow_legacy_player_tokens": True,
            **overrides,
        }
    )
