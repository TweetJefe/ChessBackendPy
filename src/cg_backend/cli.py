"""Local administration of the player registry."""

import argparse
import asyncio
import os
from uuid import UUID

from cg_backend.players.bootstrap import bootstrap_player


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    bootstrap = subparsers.add_parser(
        "bootstrap-player", help="Create a known permanent player UUID"
    )
    bootstrap.add_argument("player_id", type=UUID)
    args = parser.parse_args()
    asyncio.run(bootstrap_player(args.player_id, os.environ.get("DATABASE_URL", "")))
    print(f"Player available: {args.player_id}")


if __name__ == "__main__":
    main()
