from cg_backend.config import Settings

SERVICE_TOKEN = "service-" + "s" * 32
JWT_SECRET = "signing-" + "j" * 32


def account_settings(**overrides):
    return Settings(
        **{
            "database_url": "postgresql+asyncpg://user:pass@localhost/test",
            "service_token": SERVICE_TOKEN,
            "auth_jwt_secret": JWT_SECRET,
            "allow_insecure_local": True,
            **overrides,
        }
    )


async def ready():
    return True
