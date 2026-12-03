"""Pydantic models mirroring specs/contracts/openapi/auth.yaml. Requests reject unknown fields."""

import re
from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

PASSWORD_POLICY = re.compile(r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d).{10,128}$")
POLICY_MESSAGE = "password must be 10-128 chars with an upper-case letter, a lower-case letter and a digit"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

Role = Literal["CUSTOMER", "AGENT", "ADMIN"]


def normalise_email(v: Any) -> Any:
    """BR-2: trimmed + lower-cased before storage and lookup."""
    if isinstance(v, str):
        v = v.strip().lower()
        if len(v) > 254 or not _EMAIL.match(v):
            raise ValueError("email must be a valid email address")
    return v


def check_password(v: str) -> str:
    if not PASSWORD_POLICY.match(v):
        raise ValueError(POLICY_MESSAGE)
    return v


def check_phone(v: str | None) -> str | None:
    if v is not None and not _E164.match(v):
        raise ValueError("phone must be E.164, e.g. +919876543210")
    return v


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Address(_Strict):
    line1: Annotated[str, Field(min_length=3, max_length=120)]
    line2: Annotated[str | None, Field(max_length=120)] = None
    city: Annotated[str, Field(min_length=2, max_length=60)]
    state: Annotated[str, Field(min_length=2, max_length=60)]
    pincode: Annotated[str, Field(pattern=r"^[1-9][0-9]{5}$")]


class UpdateProfileRequest(_Strict):
    """Self-service profile edit. Email and date of birth are identity data (KYC): not editable here."""

    fullName: Annotated[str | None, Field(min_length=2, max_length=100)] = None
    phone: str | None = None
    address: Address | None = None

    _phone = field_validator("phone")(check_phone)


class SignupRequest(_Strict):
    email: str
    password: str
    fullName: Annotated[str, Field(min_length=2, max_length=100)]
    phone: str | None = None
    dateOfBirth: str
    address: Address | None = None
    role: Any = None  # accepted but ignored — signup always creates CUSTOMER (BR-1, AC1)

    _email = field_validator("email", mode="before")(normalise_email)
    _password = field_validator("password")(check_password)
    _phone = field_validator("phone")(check_phone)

    @field_validator("dateOfBirth")
    @classmethod
    def _dob(cls, v: str) -> str:
        if not _DATE_ONLY.match(v):
            raise ValueError("dateOfBirth must be YYYY-MM-DD")
        try:
            date.fromisoformat(v)
        except ValueError as e:
            raise ValueError("dateOfBirth must be a real calendar date") from e
        return v


class LoginRequest(_Strict):
    email: str
    password: Annotated[str, Field(min_length=1, max_length=128)]

    _email = field_validator("email", mode="before")(normalise_email)


class RefreshTokenRequest(_Strict):
    refreshToken: Annotated[str, Field(min_length=1, max_length=200)]


class CreateUserRequest(_Strict):
    email: str
    password: str
    fullName: Annotated[str, Field(min_length=2, max_length=100)]
    phone: str | None = None
    role: Literal["AGENT", "ADMIN"]

    _email = field_validator("email", mode="before")(normalise_email)
    _password = field_validator("password")(check_password)
    _phone = field_validator("phone")(check_phone)


class UpdateStatusRequest(_Strict):
    status: Literal["ACTIVE", "DISABLED"]


class AssignAgentRequest(_Strict):
    agentId: UUID | None  # required; null unassigns


class ServiceTokenRequest(_Strict):
    clientId: Annotated[str, Field(min_length=1, max_length=100)]
    clientSecret: Annotated[str, Field(min_length=1, max_length=200)]


class UserView(BaseModel):
    id: UUID
    email: str
    fullName: str
    phone: str | None
    dateOfBirth: date | None
    role: Role
    assignedAgentId: UUID | None
    status: Literal["ACTIVE", "LOCKED", "DISABLED"]
    createdAt: str


class UserPage(BaseModel):
    items: list[UserView]
    page: int
    size: int
    total: int


class AuthTokens(BaseModel):
    accessToken: str
    refreshToken: str
    tokenType: Literal["Bearer"] = "Bearer"
    expiresIn: int
    user: UserView


class ContactView(BaseModel):
    id: UUID
    email: str
    phone: str | None
    fullName: str
    role: Role
    assignedAgentId: UUID | None
    status: Literal["ACTIVE", "LOCKED", "DISABLED"]


class ServiceToken(BaseModel):
    accessToken: str
    expiresIn: int
