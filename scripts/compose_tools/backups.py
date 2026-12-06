import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .project import ComposeProject


def backup(project: ComposeProject) -> None:
    directory = project.root / ".local/backups"
    directory.mkdir(parents=True, exist_ok=True)
    destination = (
        directory / f"cg-backend-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}.dump"
    )
    pending = destination.with_suffix(".pending")
    try:
        with pending.open("xb") as output:
            subprocess.run(
                project.command(
                    "exec",
                    "-T",
                    "postgres",
                    "pg_dump",
                    "-U",
                    "cg_backend",
                    "-d",
                    "cg_backend",
                    "--format=custom",
                ),
                stdout=output,
                check=True,
            )
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    print(destination)


def verify_backup(project: ComposeProject, backup_file: Path) -> None:
    path = backup_file.resolve()
    if not path.is_file():
        raise SystemExit("Р¤Р°Р№Р» СЂРµР·РµСЂРІРЅРѕР№ РєРѕРїРёРё РЅРµ РЅР°Р№РґРµРЅ")
    database = "verify_" + uuid4().hex
    assert database.startswith("verify_") and len(database) == 39
    prefix = project.command("exec", "-T", "postgres")
    created = False
    try:
        subprocess.run([*prefix, "createdb", "-U", "cg_backend", database], check=True)
        created = True
        with path.open("rb") as source:
            subprocess.run(
                [
                    *prefix,
                    "pg_restore",
                    "-U",
                    "cg_backend",
                    "-d",
                    database,
                    "--exit-on-error",
                ],
                stdin=source,
                check=True,
            )
        counts = subprocess.check_output(
            [
                *prefix,
                "psql",
                "-U",
                "cg_backend",
                "-d",
                database,
                "-Atc",
                "SELECT (SELECT count(*) FROM matches), (SELECT count(*) FROM auth_credentials)",
            ],
            text=True,
        ).strip()
        print(json.dumps({"restore": "verified", "matches_accounts": counts}))
    finally:
        if created:
            subprocess.run([*prefix, "dropdb", "-U", "cg_backend", database], check=True)
