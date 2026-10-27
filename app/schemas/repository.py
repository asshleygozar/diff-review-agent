from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


def validate_repository_path(value: str | None) -> str | None:
    if value is None:
        return value
    if (
        not value
        or value != value.strip()
        or value.startswith("/")
        or "\\" in value
        or any(ord(character) < 32 for character in value)
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise ValueError("OpenAPI path must be a relative file path in the repository.")
    return value


class RepositoryInstallationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    github_installation_id: int
    account_login: str
    account_type: str
    repository_selection: str
    granted_at: datetime


class AuthorizedRepositoryRead(BaseModel):
    github_repository_id: int
    owner: str
    name: str
    full_name: str
    is_private: bool
    default_branch: str | None
    schema_guard_repository_id: UUID | None = None
    is_selected: bool = False
    openapi_path: str | None = None
    monitoring_enabled: bool = False
    is_selected: bool = False


class AuthorizedRepositoryPage(BaseModel):
    items: list[AuthorizedRepositoryRead]
    page: int
    limit: int
    total_count: int
    has_more: bool


class RepositoryGrantRequest(BaseModel):
    installation_id: UUID
    github_repository_id: int = Field(gt=0)
    openapi_path: str | None = Field(default=None, max_length=1024)

    _validate_path = field_validator("openapi_path")(validate_repository_path)


class RepositoryOpenAPIPathRequest(BaseModel):
    openapi_path: str = Field(min_length=1, max_length=1024)

    _validate_path = field_validator("openapi_path")(validate_repository_path)


class RepositoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    installation_id: UUID
    github_repository_id: int
    owner: str
    name: str
    full_name: str
    is_private: bool
    default_branch: str | None
    openapi_path: str | None
    monitoring_enabled: bool
    granted_at: datetime
    revoked_at: datetime | None
    updated_at: datetime


class RepositorySchemaSnapshotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    schema_path: str
    content_hash: str
    schema_version: str
    source_ref: str | None
    source_commit_sha: str
    captured_at: datetime


class RepositoryGrantResponse(BaseModel):
    repository: RepositoryRead
    initial_snapshot: RepositorySchemaSnapshotRead | None
