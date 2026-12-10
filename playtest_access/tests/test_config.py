from pathlib import Path

import pytest

from cg_playtest.config import Settings


@pytest.mark.parametrize("overrides", [
    {"public_url": "http://localhost:8080", "platform_url": "http://localhost:8080"},
    {"download_url": "http://discord.com/channels/1/2"},
    {"public_url": "https://example.com/another-path"},
    {"public_url": "https://user:password@example.com/playtest/"},
])
def test_public_miniapp_and_download_urls_require_valid_https(overrides):
    with pytest.raises(ValueError):
        Settings(Path("data.sqlite3"), "k" * 32, "s" * 32, **overrides)


def test_cloudflare_origin_becomes_miniapp_url_and_private_platform_is_explicit():
    settings = Settings(
        Path("data.sqlite3"), "k" * 32, "s" * 32,
        public_url="https://test.trycloudflare.com", platform_url="http://backend:8000",
        allow_http=True,
    )
    assert settings.miniapp_url == "https://test.trycloudflare.com/playtest/"
    assert settings.download_url == "https://discord.gg/DVQ66DrNH"
