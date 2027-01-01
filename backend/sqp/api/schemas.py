from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from sqp.core.authz import Role

# Syntactic check only: organizations use internal and reserved domains.
EmailStr = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
]


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    display_name: str
    email: str | None
    slack_user_id: str | None
    login_enabled: bool
    roles: list[Role]
    restricted_access: bool
    curation_access: bool
    processing_access: bool
    status: str
    created_at: datetime


class SessionOut(BaseModel):
    authenticated: bool
    environment: str
    setup_required: bool
    workspace_name: str | None = None
    person: PersonOut | None = None
    csrf_token: str | None = None
    must_change_password: bool = False
    readiness_notice: str | None = None
    branding: dict[str, Any] = Field(default_factory=dict)


class SetupIn(BaseModel):
    workspace_name: str = Field(min_length=1, max_length=200)
    admin_display_name: str = Field(min_length=1, max_length=200)
    admin_email: EmailStr
    admin_password: str = Field(min_length=1, max_length=256)


class LoginIn(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class PersonCreateIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    slack_user_id: str | None = Field(default=None, max_length=64)
    roles: list[Role] = Field(default_factory=list)
    restricted_access: bool = False
    curation_access: bool = False
    processing_access: bool = False
    login_enabled: bool = False
    initial_password: str | None = Field(default=None, max_length=256)


class PersonUpdateIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    email: EmailStr | None = None
    slack_user_id: str | None = Field(default=None, max_length=64)
    roles: list[Role] | None = None
    restricted_access: bool | None = None
    curation_access: bool | None = None
    processing_access: bool | None = None
    login_enabled: bool | None = None
    status: Literal["active", "deactivated"] | None = None
    reset_password: str | None = Field(default=None, max_length=256)


ScopeKind = Literal["product", "team", "business_unit", "service", "other"]


class ScopeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: ScopeKind
    name: str
    parent_id: uuid.UUID | None
    status: str
    created_at: datetime


class ScopeCreateIn(BaseModel):
    kind: ScopeKind
    name: str = Field(min_length=1, max_length=200)
    parent_id: uuid.UUID | None = None


class ScopeUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_id: uuid.UUID | None = None
    status: Literal["active", "archived"] | None = None


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    category: str
    occurred_at: datetime
    recorded_at: datetime
    origin: str
    actor_type: str
    actor_id: uuid.UUID | None
    subject_type: str
    subject_id: str
    payload: dict[str, object]
