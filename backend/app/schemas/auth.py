from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

_TIMEZONES = frozenset(available_timezones())


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterRequest(StrictModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    display_name: str = Field(min_length=1, max_length=120)


class LoginRequest(StrictModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TokenRequest(StrictModel):
    token: str = Field(min_length=16, max_length=128)


class EmailRequest(StrictModel):
    email: EmailStr


class ResetPasswordRequest(StrictModel):
    token: str = Field(min_length=16, max_length=128)
    new_password: str = Field(min_length=1, max_length=256)


class ChangePasswordRequest(StrictModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class MessageResponse(BaseModel):
    message: str


class CsrfResponse(BaseModel):
    csrf_token: str


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    plan: str
    role: str


WritingContentType = Literal["linkedin_post", "linkedin_article", "newsletter", "blog_post", "email", "other"]


class ProfileOut(BaseModel):
    display_name: str
    headline: str | None
    industry: str | None
    timezone: str
    ai_training_opt_in: bool
    default_content_type: WritingContentType | None = None
    default_mode: str | None = None
    default_audience: str | None = None


class MeResponse(BaseModel):
    id: uuid.UUID
    email: str
    email_verified: bool
    roles: list[str]
    permissions: list[str]
    created_at: datetime
    profile: ProfileOut
    workspace: WorkspaceOut


class SessionInfo(BaseModel):
    expires_at: datetime
    access_expires_at: datetime


class ProfileUpdate(StrictModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    headline: str | None = Field(default=None, max_length=220)
    industry: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    ai_training_opt_in: bool | None = None
    # Writing defaults for the Studio. null clears a default.
    default_content_type: WritingContentType | None = None
    default_mode: str | None = Field(default=None, max_length=64)
    default_audience: str | None = Field(default=None, max_length=300)

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in _TIMEZONES:
            raise ValueError("Unknown time zone. Use an IANA name such as Europe/London.")
        return value


class SessionOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    ip: str | None
    user_agent: str | None
    current: bool
