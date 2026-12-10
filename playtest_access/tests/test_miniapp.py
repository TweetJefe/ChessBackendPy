import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from cg_playtest.api import create_app
from cg_playtest.service import AccessError

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def telegram_data(user=123, timestamp=None, **extra):
    data = {
        "auth_date": str(int(time.time()) if timestamp is None else timestamp),
        "user": json.dumps({"id": user, "first_name": "Tester"}, separators=(",", ":")),
        "query_id": "test-query",
        **extra,
    }
    key = hmac.digest(b"WebAppData", TOKEN.encode(), "sha256")
    check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    return urlencode({**data, "hash": hmac.new(key, check.encode(), hashlib.sha256).hexdigest()})


class Participants:
    def __init__(self):
        self.calls = []
        self.failure = None

    def reserve(self, player_id, username):
        self.calls.append((player_id, username))
        if self.failure:
            raise self.failure


def test_enrollment_card_reopen_activation_and_login(service):
    participants = Participants()
    app = create_app(
        service,
        "s" * 32,
        bot_token=TOKEN,
        participants=participants,
        download_url="https://discord.gg/DVQ66DrNH",
    )
    auth = {"Authorization": "tma " + telegram_data()}
    with TestClient(app) as client:
        before = client.get("/playtest/api/state?wave=alpha", headers=auth).json()
        assert before["invitation"] is None and before["wave"]["issued"] == 0
        enrolled = client.post(
            "/playtest/api/enroll", headers=auth, json={"wave": "alpha", "username": "Shadow"}
        )
        assert enrolled.status_code == 200
        card = enrolled.json()
        assert card["download_url"] == "https://discord.gg/DVQ66DrNH"
        assert card["username"] == "shadow"
        assert card["invitation"]["number"] == 1
        code = card["invitation"]["code"]
        assert code and "telegram" not in enrolled.text
        assert client.get("/playtest/api/state?wave=alpha", headers=auth).json() == card
        assert (
            client.post(
                "/playtest/api/enroll", headers=auth, json={"wave": "alpha", "username": "SHADOW"}
            ).json()
            == card
        )
        assert service.statistics("alpha")["issued"] == 1
        grant = service.redeem(code, "a" * 43)
        assert grant.username == "shadow"
        assert grant.subject == participants.calls[0][0]
        logged_in = client.post("/playtest/api/login", headers=auth, json={"wave": "alpha"})
        assert logged_in.status_code == 200
        login = logged_in.json()["invitation"]["login_code"]
        assert service.redeem(login, "b" * 43).subject == grant.subject
        assert service.statistics("alpha")["issued"] == 1
        assert client.get("/playtest/").status_code == 200
        assert client.get("/playtest/style.css").status_code == 200
        assert client.get("/playtest/app.js").status_code == 200
        assert client.get("/playtest/assets/cursed-grid-background.png").status_code == 200


@pytest.mark.parametrize(
    "data",
    [
        "",
        "forged",
        telegram_data() + "&hash=" + "0" * 64,
        telegram_data(timestamp=int(time.time()) - 3601),
        telegram_data(timestamp=int(time.time()) + 120),
        telegram_data(user="123"),
        telegram_data(user=-1),
    ],
)
def test_miniapp_rejects_untrusted_expired_and_ambiguous_identity(service, data):
    with TestClient(create_app(service, "s" * 32, bot_token=TOKEN)) as client:
        reply = client.get(
            "/playtest/api/state?wave=alpha", headers={"Authorization": "tma " + data}
        )
        assert reply.status_code == 401
        assert reply.json() == {"detail": "telegram_auth_required"}
        assert service.statistics("alpha")["issued"] == 0


def test_identity_cannot_be_overridden_by_body_and_names_are_unique(service):
    participants = Participants()
    with TestClient(
        create_app(service, "s" * 32, bot_token=TOKEN, participants=participants)
    ) as client:
        auth = {"Authorization": "tma " + telegram_data()}
        assert (
            client.post(
                "/playtest/api/enroll",
                headers=auth,
                json={
                    "wave": "alpha",
                    "username": "shadow",
                    "telegram_user_id": 456,
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/playtest/api/enroll",
                headers=auth,
                json={
                    "wave": "alpha",
                    "username": "shadow",
                },
            ).status_code
            == 200
        )
        other = {"Authorization": "tma " + telegram_data(user=456)}
        reply = client.post(
            "/playtest/api/enroll",
            headers=other,
            json={
                "wave": "alpha",
                "username": "SHADOW",
            },
        )
        assert reply.status_code == 409 and reply.json()["detail"] == "username_unavailable"
        assert service.statistics("alpha")["issued"] == 1


def test_platform_failure_does_not_spend_quota_and_retry_has_stable_player_id(service):
    participants = Participants()
    participants.failure = AccessError("platform_unavailable", 503)
    with pytest.raises(AccessError):
        service.enroll("alpha", 123, "shadow", participants)
    assert service.statistics("alpha")["issued"] == 0
    first_id = participants.calls[0][0]
    participants.failure = None
    service.enroll("alpha", 123, "shadow", participants)
    assert participants.calls[-1][0] == first_id


def test_concurrent_enrollment_has_unique_numbers_and_respects_quota(service):
    participants = Participants()

    def enroll(number):
        try:
            return service.enroll("alpha", number, f"tester_{number}", participants)
        except AccessError as error:
            assert error.code == "capacity_reached"
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        cards = [card for card in pool.map(enroll, range(1, 21)) if card]
    assert {card["invitation"]["number"] for card in cards} == {1, 2, 3}
    assert len(participants.calls) == 3


def test_user_keeps_nickname_and_profile_between_waves(service):
    participants = Participants()
    now = service.test_now[0]
    service.create_playtest("wave-3", "Волна III", now, now, now + 3600)
    first = service.enroll("alpha", 123, "shadow", participants)
    second = service.enroll("wave-3", 123, "shadow", participants)
    assert second["invitation"]["number"] == first["invitation"]["number"] == 1
    assert second["username"] == "shadow"
    a = service.redeem(first["invitation"]["code"], "a" * 43)
    b = service.redeem(second["invitation"]["code"], "b" * 43)
    assert a.subject == b.subject
    assert second["wave"]["capacity"] == 30
