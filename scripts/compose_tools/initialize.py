from pathlib import Path

from .project import ComposeProject
from .secrets import ensure_credentials
from .tls import ensure_certificates, ensure_client_truststore


def initialize(
    project: ComposeProject, server_source: Path, java_home: Path | None, port: int
) -> None:
    source = server_source.resolve()
    if not (source / "apps/game_server/src/mobachess_server/app.py").is_file():
        raise SystemExit("GAME_SERVER_SOURCE не указывает на игровой сервер")
    if not 1024 <= port <= 65535:
        raise SystemExit("Порт должен быть в диапазоне 1024..65535")
    directory = project.config_dir / "secrets"
    directory.mkdir(parents=True, exist_ok=True)
    ensure_credentials(directory)
    ensure_certificates(directory)
    if not project.env_file.exists():
        project.env_file.write_text(
            f"COMPOSE_PROJECT_NAME=mobachess-local\nGAME_SERVER_SOURCE={source.as_posix()}\n"
            f"HTTPS_PORT={port}\nMATCH_SECONDS=1800\nBALANCE_VERSION=python-rules-local-v1\n",
            encoding="utf-8",
        )
    if java_home is not None:
        ensure_client_truststore(
            java_home, directory / "ca.crt", project.config_dir / "client-truststore.p12"
        )
    print(f"Локальная конфигурация готова: {project.env_file}")
    print("Игровой сервер подключается только для чтения; секреты не выводятся.")
