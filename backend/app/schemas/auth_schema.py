"""Pydantic schemas for authentication and account administration."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["admin", "reviewer", "read_only"]


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    role: str
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user: UserOut


class UserCreateRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)
    role: Role
    reason: str = Field(min_length=1)


class UserUpdateRequest(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    reason: str = Field(min_length=1)


class PasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1)
