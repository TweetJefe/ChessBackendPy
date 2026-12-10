import hashlib
import hmac
import json
import re
import time
from urllib.parse import parse_qsl

from .service import AccessError


class TelegramAuthenticator:
    def __init__(self, bot_token: str, clock=time.time, max_age: int = 3600):
        self._key = hmac.digest(b"WebAppData", bot_token.encode(), "sha256") if bot_token else None
        self.clock, self.max_age = clock, max_age

    def authenticate(self, authorization: str) -> int:
        if self._key is None:
            raise AccessError("miniapp_unavailable", 503)
        try:
            if not authorization.startswith("tma ") or len(authorization) > 16384:
                raise ValueError()
            pairs = parse_qsl(
                authorization[4:], keep_blank_values=True, strict_parsing=True, max_num_fields=30
            )
            data = dict(pairs)
            if len(data) != len(pairs):
                raise ValueError()
            supplied = data.pop("hash")
            if not re.fullmatch(r"[a-f0-9]{64}", supplied):
                raise ValueError()
            check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
            expected = hmac.new(self._key, check.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(supplied, expected):
                raise ValueError()
            age = self.clock() - int(data["auth_date"])
            if not -30 <= age <= self.max_age:
                raise ValueError()
            user = json.loads(data["user"])
            identity = user["id"]
            if type(identity) is not int or not 0 < identity < 2**63:
                raise ValueError()
            return identity
        except (ValueError, KeyError, TypeError):
            raise AccessError("telegram_auth_required", 401) from None
