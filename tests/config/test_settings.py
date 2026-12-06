import pytest

from tests.support.legacy import SERVICE_TOKEN, WHITE, legacy_settings


@pytest.mark.parametrize(
    "overrides",
    [
        {"allow_insecure_local": False},
        {"grpc_bind": "0.0.0.0:50051"},
        {"http_host": "0.0.0.0"},
        {"service_token": "short"},
        {"player_tokens": {SERVICE_TOKEN: WHITE}},
    ],
)
def test_configuration_rejects_unsafe_listener_or_credentials(overrides):
    with pytest.raises(ValueError):
        legacy_settings(**overrides)


@pytest.mark.parametrize(
    "token", ["x" * 32 + "é", "x" * 32 + " ", "x" * 32 + "\n", "x" * 32 + "\0"]
)
@pytest.mark.parametrize("credential", ["service", "player"])
def test_configuration_rejects_tokens_illegal_in_transport_headers(token, credential):
    overrides = (
        {"service_token": token} if credential == "service" else {"player_tokens": {token: WHITE}}
    )
    with pytest.raises(ValueError):
        legacy_settings(**overrides)
