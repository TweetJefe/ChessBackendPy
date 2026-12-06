import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519


def save_private(path: Path, content: bytes) -> None:
    with path.open("xb") as output:
        output.write(content)
    path.chmod(0o600)


def private_bytes(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def ensure_credentials(directory: Path) -> None:
    for name in ("postgres_password", "service_token", "auth_jwt_secret"):
        if not (directory / name).exists():
            save_private(directory / name, secrets.token_urlsafe(48).encode())
    if not (directory / "database_url").exists():
        password = (directory / "postgres_password").read_text().strip()
        value = f"postgresql+asyncpg://cg_backend:{password}@postgres:5432/cg_backend"
        save_private(directory / "database_url", value.encode())
    if not (directory / "game_ticket_private.pem").exists():
        key = ed25519.Ed25519PrivateKey.generate()
        save_private(directory / "game_ticket_private.pem", private_bytes(key))
    else:
        key = serialization.load_pem_private_key(
            (directory / "game_ticket_private.pem").read_bytes(), None
        )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    public_path = directory / "game_ticket_public.pem"
    if not public_path.exists():
        save_private(public_path, public)
    elif public_path.read_bytes() != public:
        raise SystemExit("Ключи игровых билетов не соответствуют друг другу")
