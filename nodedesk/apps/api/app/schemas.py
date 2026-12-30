from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator


class SignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(default="", max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: UUID
    email: str
    full_name: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class MembershipOut(BaseModel):
    organization_id: UUID
    organization_name: str
    organization_slug: str
    role: str


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=60)

    @field_validator("slug")
    @classmethod
    def slug_format(cls, v: str) -> str:
        v = v.strip().lower()
        if not v.replace("-", "").isalnum():
            raise ValueError("slug may contain only letters, digits and hyphens")
        return v


class OrganizationOut(BaseModel):
    id: UUID
    name: str
    slug: str
    role: str | None = None
    created_at: datetime


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=60)
    kind: str = Field(default="client")

    @field_validator("kind")
    @classmethod
    def kind_allowed(cls, v: str) -> str:
        if v not in ("agency", "client"):
            raise ValueError("kind must be 'agency' or 'client'")
        return v


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    status: str | None = None

    @field_validator("status")
    @classmethod
    def status_allowed(cls, v: str | None) -> str | None:
        if v is not None and v not in ("active", "paused", "archived"):
            raise ValueError("status must be active, paused or archived")
        return v


class WorkspaceOut(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    slug: str
    kind: str
    status: str
    created_at: datetime


class WorkspaceMemberAdd(BaseModel):
    email: EmailStr
    role: str = Field(default="viewer")

    @field_validator("role")
    @classmethod
    def role_allowed(cls, v: str) -> str:
        if v not in ("manager", "operator", "viewer"):
            raise ValueError("role must be manager, operator or viewer")
        return v


class WorkspaceMemberOut(BaseModel):
    id: UUID
    workspace_id: UUID
    user_id: UUID
    role: str
    email: str | None = None
