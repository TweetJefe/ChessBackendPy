"""A configured game target is never supplied by an untrusted client."""

import ipaddress
from urllib.parse import urlsplit


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_server_url(url: str, *, allow_insecure_local: bool = False) -> str:
    try:
        target = urlsplit(url)
        port = target.port
    except ValueError as error:
        raise ValueError("GAME_SERVER_URL must be a WSS URL") from error
    if (
        not target.hostname
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or target.path != "/ws"
        or any(ord(c) < 33 or ord(c) > 126 for c in url)
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ValueError("GAME_SERVER_URL must be a WSS URL ending in /ws")
    if target.scheme != "wss" and not (
        target.scheme == "ws" and allow_insecure_local and is_loopback(target.hostname)
    ):
        raise ValueError("GAME_SERVER_URL requires WSS; development WS is loopback-only")
    return url
