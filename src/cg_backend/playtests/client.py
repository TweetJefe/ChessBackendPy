import asyncio
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID


class PlaytestError(ValueError):
    def __init__(self, code: str, status: int):
        self.code, self.status = code, status
        super().__init__(code)


@dataclass(frozen=True)
class PlaytestGrant:
    player_id: UUID
    playtest_id: str
    ends_at: datetime
    username: str | None = None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PlaytestClient:
    def __init__(self, url: str, api_token: str):
        self._url, self._api_token = url.rstrip("/") + "/v1/redeem", api_token

    async def redeem(self, code: str, attempt_secret: str) -> PlaytestGrant:
        return await asyncio.to_thread(self._redeem, code, attempt_secret)

    def _redeem(self, code, attempt_secret):
        request = Request(
            self._url,
            method="POST",
            data=json.dumps(
                {
                    "code": code,
                    "attempt_secret": attempt_secret,
                }
            ).encode(),
            headers={
                "Authorization": "Bearer " + self._api_token,
                "Content-Type": "application/json",
            },
        )
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
                result = json.loads(response.read(4096))
            slug = result["playtest_id"]
            if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", slug):
                raise ValueError("Invalid playtest")
            if type(result["ends_at"]) is not int:
                raise ValueError("Invalid expiry")
            return PlaytestGrant(
                UUID(result["subject"]),
                slug,
                datetime.fromtimestamp(result["ends_at"], UTC),
                result.get("username"),
            )
        except HTTPError as error:
            if error.code in {401, 403, 404, 409, 422}:
                try:
                    code = json.loads(error.read(4096)).get("detail")
                except (ValueError, AttributeError):
                    code = None
                if code in {
                    "invalid_code",
                    "playtest_ended",
                    "playtest_not_started",
                    "code_already_used",
                    "code_expired",
                }:
                    raise PlaytestError(code, error.code) from None
            raise PlaytestError("playtest_unavailable", 503) from None
        except (URLError, OSError, ValueError, KeyError, TypeError, OverflowError):
            raise PlaytestError("playtest_unavailable", 503) from None
