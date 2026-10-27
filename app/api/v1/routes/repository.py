import secrets
from datetime import datetime, timezone
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.routes.auth import get_current_user, get_github_access_token
from app.core.config import settings
from app.db.database_session import get_session
from app.models.repository import Repository, RepositoryInstallation
from app.models.repository import RepositorySchemaSnapshot
from app.models.user import User
from app.schemas.repository import (
    AuthorizedRepositoryPage,
    AuthorizedRepositoryRead,
    RepositoryGrantRequest,
    RepositoryGrantResponse,
    RepositoryInstallationRead,
    RepositoryOpenAPIPathRequest,
    RepositoryRead,
    RepositorySchemaSnapshotRead,
)
from app.services.github_app import (
    capture_initial_snapshot,
    get_installation_access_token,
    get_installation_details,
    github_json,
    github_request,
    installation_owned_by_user,
    repository_details,
    verify_installation_account,
)

repositoryRouter = APIRouter()
installation_signer = URLSafeTimedSerializer(
    settings.SESSION_SECRET,
    salt="github-installation",
)


def _repository_metadata(github_repository: dict) -> dict:
    owner = github_repository.get("owner")
    if not isinstance(owner, dict):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned invalid repository metadata.",
        )

    github_id = github_repository.get("id")
    owner_login = owner.get("login")
    name = github_repository.get("name")
    full_name = github_repository.get("full_name")
    is_private = github_repository.get("private")
    if (
        type(github_id) is not int
        or not isinstance(owner_login, str)
        or not isinstance(name, str)
        or not isinstance(full_name, str)
        or not isinstance(is_private, bool)
    ):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned invalid repository metadata.",
        )
    default_branch = github_repository.get("default_branch")
    if default_branch is not None and not isinstance(default_branch, str):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned invalid repository metadata.",
        )
    return {
        "github_repository_id": github_id,
        "owner": owner_login,
        "name": name,
        "full_name": full_name,
        "is_private": is_private,
        "default_branch": default_branch,
    }


def _save_repository(
    db: Session,
    installation: RepositoryInstallation,
    github_repository: dict,
) -> Repository:
    metadata = _repository_metadata(github_repository)
    repository = db.scalar(
        select(Repository).where(
            Repository.github_repository_id == metadata["github_repository_id"]
        )
    )
    if repository is not None and repository.installation_id != installation.id:
        raise HTTPException(
            status_code=409,
            detail="This repository is already connected to another installation.",
        )
    if repository is None:
        repository = Repository(
            installation_id=installation.id,
            granted_at=datetime.now(timezone.utc),
            **metadata,
        )
        db.add(repository)
    else:
        for field, value in metadata.items():
            setattr(repository, field, value)
        repository.revoked_at = None
    return repository


def _capture_snapshot(
    db: Session,
    repository: Repository,
    installation_token: str,
    openapi_path: str,
) -> RepositorySchemaSnapshot:
    snapshot = capture_initial_snapshot(
        repository,
        installation_token,
        openapi_path,
    )
    existing = db.scalar(
        select(RepositorySchemaSnapshot).where(
            RepositorySchemaSnapshot.repository_id == repository.id,
            RepositorySchemaSnapshot.source_commit_sha == snapshot.source_commit_sha,
            RepositorySchemaSnapshot.schema_path == snapshot.schema_path,
        )
    )
    if existing is not None:
        return existing
    db.add(snapshot)
    return snapshot


@repositoryRouter.get("/github/install")
def begin_github_installation(user: User = Depends(get_current_user)):
    if not (
        settings.GITHUB_APP_ID
        and settings.GITHUB_APP_SLUG
        and settings.GITHUB_APP_PRIVATE_KEY
    ):
        raise HTTPException(
            status_code=503,
            detail="GitHub App integration is not configured.",
        )
    state = secrets.token_urlsafe(32)
    installation_url = (
        f"https://github.com/apps/{settings.GITHUB_APP_SLUG}/installations/new?"
        f"{urlencode({'state': state})}"
    )
    response = RedirectResponse(installation_url)
    response.set_cookie(
        key="github_install_flow",
        value=installation_signer.dumps(
            {"state": state, "user_id": str(user.id)}
        ),
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=600,
        path="/api/v1/repositories/github",
    )
    return response


@repositoryRouter.get("/github/setup")
def complete_github_installation(
    installation_id: int = Query(gt=0),
    setup_action: str = Query(pattern="^(install|update)$"),
    state: str = Query(min_length=1),
    github_install_flow: str | None = Cookie(default=None),
    user: User = Depends(get_current_user),
    github_user_token: str = Depends(get_github_access_token),
    db: Session = Depends(get_session),
):
    if not github_install_flow:
        raise HTTPException(status_code=400, detail="Missing GitHub installation state.")
    try:
        flow = installation_signer.loads(github_install_flow, max_age=600)
    except BadSignature as error:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired GitHub installation state.",
        ) from error
    if (
        not isinstance(flow, dict)
        or flow.get("user_id") != str(user.id)
        or not isinstance(flow.get("state"), str)
        or not secrets.compare_digest(flow["state"], state)
    ):
        raise HTTPException(
            status_code=400,
            detail="GitHub installation state mismatch.",
        )

    details = get_installation_details(installation_id)
    account = details.get("account")
    if (
        details.get("id") != installation_id
        or not isinstance(account, dict)
        or not isinstance(account.get("login"), str)
        or not isinstance(account.get("type"), str)
        or details.get("repository_selection") not in {"selected", "all"}
    ):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned invalid installation metadata.",
        )
    verify_installation_account(account, user, github_user_token)

    installation = db.scalar(
        select(RepositoryInstallation).where(
            RepositoryInstallation.github_installation_id == installation_id
        )
    )
    if installation is not None and installation.user_id != user.id:
        raise HTTPException(
            status_code=409,
            detail="This GitHub installation is already connected to another account.",
        )
    if installation is None:
        installation = RepositoryInstallation(
            github_installation_id=installation_id,
            user_id=user.id,
            account_login=account["login"],
            account_type=account["type"],
            repository_selection=details["repository_selection"],
        )
        db.add(installation)
    else:
        installation.account_login = account["login"]
        installation.account_type = account["type"]
        installation.repository_selection = details["repository_selection"]
        installation.granted_at = datetime.now(timezone.utc)
        installation.revoked_at = None
    db.commit()

    username = user.github_username or ""
    response = RedirectResponse(
        f"{settings.FRONTEND_ORIGIN}/{username}?"
        f"{urlencode({'github_installation': 'connected'})}",
        status_code=303,
    )
    response.delete_cookie(
        "github_install_flow",
        path="/api/v1/repositories/github",
    )
    return response


@repositoryRouter.get(
    "/installations",
    response_model=list[RepositoryInstallationRead],
)
def list_installations(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    return db.scalars(
        select(RepositoryInstallation)
        .where(
            RepositoryInstallation.user_id == user.id,
            RepositoryInstallation.revoked_at.is_(None),
        )
        .order_by(RepositoryInstallation.granted_at.desc())
    ).all()


@repositoryRouter.get("/", response_model=list[RepositoryRead])
def list_saved_repositories(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    return db.scalars(
        select(Repository)
        .join(RepositoryInstallation)
        .where(
            RepositoryInstallation.user_id == user.id,
            RepositoryInstallation.revoked_at.is_(None),
            Repository.is_selected.is_(True),
            Repository.revoked_at.is_(None),
        )
        .order_by(Repository.updated_at.desc())
    ).all()


@repositoryRouter.get(
    "/authorized-repositories",
    response_model=AuthorizedRepositoryPage,
)
def list_authorized_repositories(
    installation_id: UUID,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=10, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    installation = db.get(RepositoryInstallation, installation_id)
    if installation is None or not installation_owned_by_user(installation, user):
        raise HTTPException(
            status_code=404,
            detail="GitHub installation was not found.",
        )

    access_token = get_installation_access_token(
        installation.github_installation_id
    )
    response_data = github_json(
        github_request(
            "GET",
            "/installation/repositories",
            token=access_token,
            params={"per_page": limit, "page": page},
        )
    )
    github_repositories = response_data.get("repositories")
    total_count = response_data.get("total_count")
    if (
        not isinstance(github_repositories, list)
        or not isinstance(total_count, int)
        or any(not isinstance(item, dict) for item in github_repositories)
    ):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned an invalid repository page.",
        )

    github_ids = [
        item["id"]
        for item in github_repositories
        if type(item.get("id")) is int
    ]
    existing_repositories = db.scalars(
        select(Repository).where(
            Repository.installation_id == installation.id,
            Repository.github_repository_id.in_(github_ids),
            Repository.revoked_at.is_(None),
        )
    ).all() if github_ids else []
    repositories_by_github_id = {
        repository.github_repository_id: repository
        for repository in existing_repositories
    }
    items = []
    for github_repository in github_repositories:
        metadata = _repository_metadata(github_repository)
        repository = repositories_by_github_id.get(
            metadata["github_repository_id"]
        )
        items.append(AuthorizedRepositoryRead(
            **metadata,
            schema_guard_repository_id=repository.id if repository else None,
            openapi_path=repository.openapi_path if repository else None,
            monitoring_enabled=(
                repository.monitoring_enabled if repository else False
            ),
            is_selected=repository.is_selected if repository else False,
        ))
    return AuthorizedRepositoryPage(
        items=items,
        page=page,
        limit=limit,
        total_count=total_count,
        has_more=page * limit < total_count,
    )


@repositoryRouter.post(
    "/",
    response_model=RepositoryGrantResponse,
    status_code=201,
)
def grant_repository(
    body: RepositoryGrantRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    installation = db.get(RepositoryInstallation, body.installation_id)
    if installation is None or not installation_owned_by_user(installation, user):
        raise HTTPException(
            status_code=404,
            detail="GitHub installation was not found.",
        )

    access_token = get_installation_access_token(
        installation.github_installation_id
    )
    github_repository = repository_details(
        body.github_repository_id,
        access_token,
    )
    if github_repository.get("id") != body.github_repository_id:
        raise HTTPException(
            status_code=502,
            detail="GitHub returned invalid repository metadata.",
        )
    repository = _save_repository(db, installation, github_repository)
    repository.is_selected = True
    snapshot = None
    if body.openapi_path is not None:
        db.flush()
        snapshot = _capture_snapshot(
            db,
            repository,
            access_token,
            body.openapi_path,
        )
        repository.openapi_path = body.openapi_path
        repository.monitoring_enabled = True
    db.commit()
    db.refresh(repository)
    if snapshot is not None:
        db.refresh(snapshot)
    return RepositoryGrantResponse(
        repository=RepositoryRead.model_validate(repository),
        initial_snapshot=(
            RepositorySchemaSnapshotRead.model_validate(snapshot)
            if snapshot is not None
            else None
        ),
    )


@repositoryRouter.put(
    "/{repository_id}/openapi-path",
    response_model=RepositoryGrantResponse,
)
def configure_openapi_path(
    repository_id: UUID,
    body: RepositoryOpenAPIPathRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_session),
):
    repository = db.scalar(
        select(Repository)
        .join(RepositoryInstallation)
        .where(
            Repository.id == repository_id,
            RepositoryInstallation.user_id == user.id,
            RepositoryInstallation.revoked_at.is_(None),
            Repository.revoked_at.is_(None),
        )
    )
    if repository is None:
        raise HTTPException(status_code=404, detail="Repository was not found.")

    access_token = get_installation_access_token(
        repository.installation.github_installation_id
    )
    snapshot = _capture_snapshot(
        db,
        repository,
        access_token,
        body.openapi_path,
    )
    repository.openapi_path = body.openapi_path
    repository.monitoring_enabled = True
    db.commit()
    db.refresh(repository)
    db.refresh(snapshot)
    return RepositoryGrantResponse(
        repository=RepositoryRead.model_validate(repository),
        initial_snapshot=RepositorySchemaSnapshotRead.model_validate(snapshot),
    )