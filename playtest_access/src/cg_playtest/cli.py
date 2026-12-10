import argparse
import asyncio
import json
from datetime import datetime

import uvicorn

from .config import Settings
from .database import Database
from .service import AccessService


def utc_timestamp(value):
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError("Specify timezone, for example 2026-12-15T18:00:00Z")
    return int(moment.timestamp())


def main():
    parser = argparse.ArgumentParser(description="Управление закрытыми плейтестами CursedGrid")
    commands = parser.add_subparsers(dest="command", required=True)
    api = commands.add_parser("api")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8080)
    commands.add_parser("bot")
    create = commands.add_parser("create")
    create.add_argument("slug")
    create.add_argument("--title", required=True)
    create.add_argument("--issue-from", required=True, type=utc_timestamp)
    create.add_argument("--starts", required=True, type=utc_timestamp)
    create.add_argument("--ends", required=True, type=utc_timestamp)
    create.add_argument("--capacity", type=int, default=30)
    commands.add_parser("list")
    stats = commands.add_parser("stats")
    stats.add_argument("slug")
    args = parser.parse_args()
    if args.command == "api":
        uvicorn.run(
            "cg_playtest.api:application",
            factory=True,
            host=args.host,
            port=args.port,
            proxy_headers=False,
        )
        return
    settings = Settings.from_env()
    database = Database(settings.database_path)
    try:
        database.initialize()
        service = AccessService(database, settings.key_secret)
        if args.command == "bot":
            from .bot import run_bot

            asyncio.run(
                run_bot(service, settings.bot_token, settings.miniapp_url, settings.default_wave)
            )
        elif args.command == "create":
            service.create_playtest(
                args.slug, args.title, args.issue_from, args.starts, args.ends, args.capacity
            )
            print(f"Создан плейтест {args.slug}")
        elif args.command == "list":
            for playtest in service.list_playtests():
                print(playtest.slug, playtest.title)
        else:
            print(json.dumps(service.statistics(args.slug), ensure_ascii=False))
    finally:
        database.close()
