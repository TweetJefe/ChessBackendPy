from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import select

from cg_playtest.database import Database
from cg_playtest.models import AccessKey
from cg_playtest.service import AccessError, AccessService

ATTEMPT = "a" * 43


def test_same_telegram_gets_same_key_without_consuming_another_place(service):
    first = service.issue("alpha", 123)
    assert first.code == service.issue("alpha", 123).code
    assert service.statistics("alpha") == {
        "playtest": "alpha",
        "capacity": 3,
        "issued": 1,
        "activated": 0,
    }
    with service.database.engine.connect() as connection:
        key = connection.execute(select(AccessKey)).mappings().one()
    assert key["telegram_user_id"] == 123 and key["is_used"] is False
    assert first.code not in str(key)


def test_redeem_once_with_bounded_idempotent_transport_retries(service):
    key = service.issue("alpha", 123).code
    grant = service.redeem(key.lower().replace("-", " "), ATTEMPT)
    assert grant == service.redeem(key, ATTEMPT)
    with pytest.raises(AccessError, match="code_already_used"):
        service.redeem(key, "b" * 43)
    invitation = service.issue("alpha", 123)
    assert invitation.is_used and invitation.code is None
    assert service.statistics("alpha")["activated"] == 1
    service.test_now[0] += 120
    with pytest.raises(AccessError, match="code_already_used"):
        service.redeem(key, ATTEMPT)


def test_recovery_code_keeps_profile_and_quota_and_cannot_reactivate_invitation(service):
    key = service.issue("alpha", 123).code
    with pytest.raises(AccessError, match="activation_required"):
        service.login_code("alpha", 123)
    grant = service.redeem(key, ATTEMPT)
    login = service.login_code("alpha", 123)
    assert login == service.login_code("alpha", 123)
    assert service.redeem(login, "b" * 43) == grant
    with pytest.raises(AccessError, match="code_already_used"):
        service.redeem(login, "c" * 43)
    assert service.login_code("alpha", 123) != login
    assert service.statistics("alpha")["issued"] == 1
    with pytest.raises(AccessError, match="activation_required"):
        service.login_code("alpha", 124)


def test_login_code_expires_and_can_be_replaced_by_telegram_owner(service):
    service.redeem(service.issue("alpha", 123).code, ATTEMPT)
    login = service.login_code("alpha", 123)
    service.test_now[0] += 600
    with pytest.raises(AccessError, match="code_expired"):
        service.redeem(login, ATTEMPT)
    replacement = service.login_code("alpha", 123)
    assert replacement != login
    assert service.redeem(replacement, ATTEMPT).playtest_id == "alpha"


def test_independent_playtests_and_issue_before_start(service):
    now = service.test_now[0]
    service.create_playtest("beta", "Бета", now, now + 60, now + 120, 1)
    beta = service.issue("beta", 123).code
    alpha = service.issue("alpha", 123).code
    assert beta != alpha
    with pytest.raises(AccessError, match="playtest_not_started"):
        service.redeem(beta, ATTEMPT)
    service.test_now[0] += 60
    assert service.redeem(beta, ATTEMPT).subject == service.redeem(alpha, ATTEMPT).subject
    service.test_now[0] += 60
    for action in (
        lambda: service.redeem(beta, ATTEMPT),
        lambda: service.issue("beta", 123),
        lambda: service.login_code("beta", 123),
    ):
        with pytest.raises(AccessError, match="playtest_ended"):
            action()
    assert [p.slug for p in service.list_playtests()] == ["alpha"]


def test_quota_and_activation_are_atomic_across_independent_connections(service):
    other_db = Database(Path(service.database.engine.url.database))
    other = AccessService(other_db, "k" * 32, service.clock)
    try:

        def issue(user):
            try:
                return (service if user % 2 else other).issue("alpha", user).code
            except AccessError as error:
                assert error.code == "capacity_reached"
                return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            codes = list(pool.map(issue, range(1, 25)))
        assert len([code for code in codes if code]) == 3
        code = next(code for code in codes if code)

        def redeem(number):
            try:
                (service if number % 2 else other).redeem(code, f"{number:043d}")
                return True
            except AccessError as error:
                assert error.code == "code_already_used"
                return False

        with ThreadPoolExecutor(max_workers=12) as pool:
            assert sum(pool.map(redeem, range(24))) == 1
    finally:
        other_db.close()


def test_restart_returns_original_key_and_login_code(service):
    key = service.issue("alpha", 123).code
    restarted = AccessService(service.database, "k" * 32, service.clock)
    assert restarted.issue("alpha", 123).code == key
    restarted.redeem(key, ATTEMPT)
    code = restarted.login_code("alpha", 123)
    assert service.login_code("alpha", 123) == code


@pytest.mark.parametrize("code", ["", "hello", "CG" + "A" * 31, "CG" + "А" * 32])
def test_malformed_codes_are_rejected(service, code):
    with pytest.raises(AccessError, match="invalid_code"):
        service.redeem(code, ATTEMPT)


def test_unlimited_test_and_immutable_configuration(service):
    now = service.test_now[0]
    service.create_playtest("open", "Без лимита", now, now, now + 100)
    for user in range(1, 6):
        service.issue("open", user)
    assert service.statistics("open")["issued"] == 5
    with pytest.raises(ValueError, match="already exists"):
        service.create_playtest("open", "Изменённый", now, now, now + 100)
