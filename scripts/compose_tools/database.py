"""Проверка внешнего подключения без вывода строки с учётными данными."""

import ipaddress
from pathlib import Path
from urllib.parse import urlsplit


def require_external_database(path: Path) -> None:
    if not path.is_file():
        raise ValueError(f"Сохраните URL внешней PostgreSQL в {path} (файл с правами 600)")
    try:
        url = urlsplit(path.read_text().strip())
        host = url.hostname
        valid = url.scheme == "postgresql+asyncpg" and host and url.path.strip("/")
    except ValueError:
        valid = False
        host = None
    local = host is not None and host.lower() in {"localhost", "postgres"}
    if host:
        try:
            local = local or ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
    if not valid or local:
        raise ValueError("Нужен URL внешней PostgreSQL: postgresql+asyncpg://…; локальная БД не поддерживается")
