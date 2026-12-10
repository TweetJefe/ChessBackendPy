import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


def secret(name: str) -> str:
    value = os.getenv(name, "")
    path = os.getenv(name + "_FILE")
    if path:
        if value:
            raise ValueError(f"Set only {name} or {name}_FILE")
        value = Path(path).read_text().strip()
    return value


@dataclass(frozen=True)
class Settings:
    database_path: Path
    key_secret: str = field(repr=False)
    api_token: str = field(repr=False)
    bot_token: str = field(default="", repr=False)
    public_url: str = ""
    platform_url: str = ""
    download_url: str = "https://discord.gg/DVQ66DrNH"
    default_wave: str = ""
    allow_http: bool = False

    def __post_init__(self):
        for value in (self.key_secret, self.api_token):
            if len(value) < 32 or not all(33 <= ord(c) <= 126 for c in value):
                raise ValueError("Playtest secrets require at least 32 visible ASCII characters")
        if self.key_secret == self.api_token:
            raise ValueError("KEY_SECRET and API_TOKEN must differ")
        for name in ("public_url", "download_url", "platform_url"):
            value = getattr(self, name)
            if not value:
                continue
            url = urlsplit(value)
            trusted_http = name == "platform_url" and (
                self.allow_http or url.hostname in {"localhost", "127.0.0.1", "::1"}
            )
            if (
                not url.hostname
                or url.username
                or url.password
                or url.fragment
                or (url.scheme != "https" and not (url.scheme == "http" and trusted_http))
            ):
                raise ValueError(
                    "Mini App URLs require HTTPS; platform HTTP needs a trusted network"
                )
        if self.public_url and (
            urlsplit(self.public_url).path
            not in {
                "",
                "/",
                "/playtest",
                "/playtest/",
            }
            or urlsplit(self.public_url).query
        ):
            raise ValueError("PLAYTEST_PUBLIC_URL must be an origin or its /playtest/ URL")

    @property
    def miniapp_url(self):
        if not self.public_url:
            return ""
        url = urlsplit(self.public_url)
        return f"{url.scheme}://{url.netloc}/playtest/"

    @classmethod
    def from_env(cls):
        allow_http = os.getenv("PLAYTEST_ALLOW_HTTP", "false").lower()
        if allow_http not in {"true", "false"}:
            raise ValueError("PLAYTEST_ALLOW_HTTP must be true or false")
        return cls(
            Path(os.getenv("PLAYTEST_DATABASE_PATH", "data/playtests.sqlite3")),
            secret("PLAYTEST_KEY_SECRET"),
            secret("PLAYTEST_API_TOKEN"),
            secret("TELEGRAM_BOT_TOKEN"),
            os.getenv("PLAYTEST_PUBLIC_URL", ""),
            os.getenv("PLAYTEST_PLATFORM_URL", ""),
            os.getenv("PLAYTEST_DOWNLOAD_URL", cls.download_url),
            os.getenv("PLAYTEST_DEFAULT_WAVE", ""),
            allow_http == "true",
        )
