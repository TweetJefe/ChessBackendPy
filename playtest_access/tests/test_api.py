import pytest
from fastapi.testclient import TestClient

from cg_playtest.api import RedeemRequest, create_app


def test_internal_auth_and_secret_safe_validation(service):
    with TestClient(create_app(service, "s" * 32)) as client:
        key = service.issue("alpha", 123).code
        body = {"code": key, "attempt_secret": "a" * 43}
        assert client.post("/v1/redeem", json=body).status_code == 401
        auth = {"Authorization": "Bearer " + "s" * 32}
        reply = client.post("/v1/redeem", json=body, headers=auth)
        assert reply.status_code == 200 and reply.json()["playtest_id"] == "alpha"
        assert "telegram" not in reply.text and key not in reply.text
        assert reply.headers["Cache-Control"] == "no-store"
        assert client.post("/v1/redeem", json=body, headers=auth).json() == reply.json()
        assert (
            client.post(
                "/v1/redeem", json={**body, "attempt_secret": "b" * 43}, headers=auth
            ).status_code
            == 409
        )
        invalid = client.post("/v1/redeem", json={**body, "extra_secret": key}, headers=auth)
        assert invalid.status_code == 422 and key not in invalid.text
        assert key not in repr(RedeemRequest(**body))
        assert client.get("/healthz").status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer " + "x" * 32},
        [("Authorization", "Bearer " + "s" * 32), ("Authorization", "Bearer " + "s" * 32)],
    ],
)
def test_internal_endpoint_rejects_wrong_and_duplicate_credentials(service, headers):
    with TestClient(create_app(service, "s" * 32)) as client:
        assert (
            client.post(
                "/v1/redeem",
                headers=headers,
                json={
                    "code": service.issue("alpha", 123).code,
                    "attempt_secret": "a" * 43,
                },
            ).status_code
            == 401
        )
