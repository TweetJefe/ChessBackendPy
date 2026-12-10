import json
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .service import AccessError


class Participants(Protocol):
    def reserve(self, player_id: str, username: str) -> None: ...


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PlatformParticipants:
    def __init__(self, url: str, token: str):
        self._url = url.rstrip("/") + "/v1/auth/playtest-participant"
        self._token = token

    def reserve(self, player_id: str, username: str) -> None:
        request = Request(
            self._url,
            method="POST",
            data=json.dumps(
                {
                    "player_id": player_id,
                    "username": username,
                }
            ).encode(),
            headers={
                "Authorization": "Bearer " + self._token,
                "Content-Type": "application/json",
            },
        )
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
                if response.status != 204:
                    raise AccessError("platform_unavailable", 503)
        except HTTPError as error:
            error.close()
            if error.code == 409:
                raise AccessError("username_unavailable", 409) from None
            raise AccessError("platform_unavailable", 503) from None
        except (URLError, OSError):
            raise AccessError("platform_unavailable", 503) from None
