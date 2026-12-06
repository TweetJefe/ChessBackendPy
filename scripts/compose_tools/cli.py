"""Управление локальным Compose: ключи, TLS, запуск и проверяемые резервные копии."""

import argparse
import subprocess
from pathlib import Path

from .backups import backup, verify_backup
from .initialize import initialize
from .project import ComposeProject


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", help="Например desktop-linux для Docker Desktop")
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init")
    init.add_argument("--server-source", type=Path, required=True)
    init.add_argument("--java-home", type=Path)
    init.add_argument("--https-port", type=int, default=8443)
    commands.add_parser("up")
    commands.add_parser("stop")
    commands.add_parser("status")
    commands.add_parser("backup")
    verify = commands.add_parser("verify-backup")
    verify.add_argument("backup_file", type=Path)
    args = parser.parse_args()
    project = ComposeProject(Path(__file__).resolve().parents[2], args.context)
    if args.action == "init":
        initialize(project, args.server_source, args.java_home, args.https_port)
    elif args.action == "backup":
        backup(project)
    elif args.action == "verify-backup":
        verify_backup(project, args.backup_file)
    else:
        command = {
            "up": ["up", "-d", "--build", "--wait", "--wait-timeout", "180"],
            "stop": ["stop"],
            "status": ["ps"],
        }[args.action]
        subprocess.run(project.command(*command), cwd=project.root, check=True)
