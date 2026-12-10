"""Bounded auth requests and explicit public response shapes."""

import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, field_validator

from .domain import AuthMethod, normalize_device_name

Username = Annotated[
    str, Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$", strict=True, repr=False)
]
Password = Annotated[SecretStr, Field(min_length=12, max_length=128, repr=False)]


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    password: Password
    device_name: Annotated[
        str, Field(min_length=1, max_length=80, strict=True), AfterValidator(normalize_device_name)
    ] | None = None


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    recovery_key: SecretStr = Field(min_length=43, max_length=43, repr=False)
    new_password: Password


class RecoveryKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: Password


class RecoveryKeyResponse(BaseModel):
    recovery_key: str = Field(repr=False)


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: SecretStr = Field(min_length=43, max_length=43, repr=False)

    @field_validator("refresh_token")
    @classmethod
    def valid_refresh_token(cls, value: SecretStr) -> SecretStr:
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", value.get_secret_value()) is None:
            raise ValueError("Invalid refresh token format")
        return value


class TokenResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    access_token: str = Field(repr=False)
    refresh_token: str = Field(repr=False)
    expires_in: int
    refresh_expires_at: datetime
    session_id: UUID
    player_id: UUID
    username: str
    token_type: str = "bearer"
    auth_method: AuthMethod = "password"


class RegistrationResponse(TokenResponse):
    recovery_key: str = Field(repr=False)


class IdentityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    player_id: UUID
    username: str
    session_id: UUID
    auth_method: AuthMethod = "password"


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_id: UUID
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    current: bool
    device_name: str | None = None
