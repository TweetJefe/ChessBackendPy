import asyncio
import logging

from cg_backend.bootstrap.runtime import run
from cg_backend.config import Settings


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        settings = Settings.from_env()
        if settings.auth_jwt_secret is None:
            raise ValueError("AUTH_JWT_SECRET is required to start the HTTP authentication API")
    except (ValueError, KeyError) as error:
        raise SystemExit(f"Invalid configuration: {error}") from None
    try:
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
