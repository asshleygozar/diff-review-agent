import base64
import binascii
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import jwt
import yaml
from fastapi import HTTPException
from yaml.events import AliasEvent

from app.core.config import settings
from app.models.repository import RepositoryInstallation
from app.models.repository import Repository, RepositorySchemaSnapshot
from app.models.user import User

GITHUB_API_URL = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
MAX_OPENAPI_FILE_SIZE = 1024 * 1024


class _NoAliasSafeLoader(yaml.SafeLoader):
    yaml_implicit_resolvers = {
        key: [
            (tag, regexp)
            for tag, regexp in resolvers
            if tag != "tag:yaml.org,2002:timestamp"
        ]
        for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }

    def compose_node(self, parent, index):
        if self.check_event(AliasEvent):
            raise yaml.YAMLError("YAML aliases are not supported.")
        return super().compose_node(parent, index)


def _app_credentials() -> tuple[str, str]:
    if not (
        settings.GITHUB_APP_ID
        and settings.GITHUB_APP_PRIVATE_KEY
        and settings.GITHUB_APP_SLUG
    ):
        raise HTTPException(
            status_code=503,
            detail="GitHub App integration is not configured.",
        )
    return settings.GITHUB_APP_ID, settings.GITHUB_APP_PRIVATE_KEY


def create_app_jwt() -> str:
    app_id, private_key = _app_credentials()
    now = datetime.now(timezone.utc)
    claims = {
        "iat": int((now - timedelta(seconds=60)).timestamp()),
        "exp": int((now + timedelta(minutes=9)).timestamp()),
        "iss": app_id,
    }

    try:
        return jwt.encode(
            claims,
            private_key.replace("\\n", "\n"),
            algorithm="RS256",
        )
    except (jwt.PyJWTError, ValueError) as error:
        raise HTTPException(
            status_code=503,
            detail="GitHub App credentials are invalid.",
        ) from error


def github_request(
    method: str,
    path: str,
    *,
    token: str,
    params: dict[str, int | str] | None = None,
) -> httpx.Response:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
    }

    try:
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            response = client.request(
                method,
                f"{GITHUB_API_URL}{path}",
                headers=headers,
                params=params,
            )
    except httpx.TimeoutException as error:
        raise HTTPException(
            status_code=504,
            detail="GitHub API request timed out.",
        ) from error
    except httpx.RequestError as error:
        raise HTTPException(
            status_code=502,
            detail="GitHub API request failed.",
        ) from error

    if response.is_redirect:
        raise HTTPException(
            status_code=502,
            detail="GitHub API returned an unexpected redirect.",
        )
    if response.status_code == 404:
        raise HTTPException(
            status_code=404,
            detail="GitHub resource was not found or is not accessible.",
        )
    if response.status_code == 401:
        raise HTTPException(
            status_code=409,
            detail="GitHub installation authorization is no longer valid.",
        )
    if response.status_code == 429 or (
        response.status_code == 403
        and (
            response.headers.get("X-RateLimit-Remaining") == "0"
            or "Retry-After" in response.headers
        )
    ):
        raise HTTPException(
            status_code=503,
            detail="GitHub API rate limit exceeded.",
        )
    if response.status_code == 403:
        raise HTTPException(
            status_code=403,
            detail="GitHub denied access; verify the account's permissions and authorization.",
        )
    if response.is_error:
        raise HTTPException(
            status_code=502,
            detail="GitHub API request failed.",
        )
    return response


def github_json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError as error:
        raise HTTPException(
            status_code=502,
            detail="GitHub returned an invalid response.",
        ) from error
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned an invalid response.",
        )
    return data


def get_installation_access_token(installation_id: int) -> str:
    response = github_request(
        "POST",
        f"/app/installations/{installation_id}/access_tokens",
        token=create_app_jwt(),
    )
    access_token = github_json(response).get("token")
    if not isinstance(access_token, str) or not access_token:
        raise HTTPException(
            status_code=502,
            detail="GitHub did not return an installation access token.",
        )
    return access_token


def get_installation_details(installation_id: int) -> dict:
    return github_json(
        github_request(
            "GET",
            f"/app/installations/{installation_id}",
            token=create_app_jwt(),
        )
    )


def verify_installation_account(
    account: dict,
    user: User,
    github_user_token: str,
) -> None:
    account_id = account.get("id")
    account_type = account.get("type")
    account_login = account.get("login")
    if account_type == "User":
        if type(account_id) is not int or account_id != user.github_user_id:
            raise HTTPException(
                status_code=403,
                detail="This GitHub installation is not for your account.",
            )
        return
    if account_type != "Organization" or not isinstance(account_login, str):
        raise HTTPException(
            status_code=403,
            detail="This GitHub installation account cannot be verified.",
        )

    try:
        membership = github_json(
            github_request(
                "GET",
                f"/user/memberships/orgs/{quote(account_login, safe='')}",
                token=github_user_token,
            )
        )
    except HTTPException as error:
        if error.status_code == 404:
            raise HTTPException(
                status_code=403,
                detail="You are not an administrator of this GitHub organization.",
            ) from error
        raise
    if membership.get("state") != "active" or membership.get("role") != "admin":
        raise HTTPException(
            status_code=403,
            detail="You are not an administrator of this GitHub organization.",
        )


def repository_details(
    github_repository_id: int,
    installation_token: str,
) -> dict:
    return github_json(
        github_request(
            "GET",
            f"/repositories/{github_repository_id}",
            token=installation_token,
        )
    )


def _openapi_document(
    repository: Repository,
    installation_token: str,
    schema_path: str,
) -> tuple[dict, str, str, str]:
    path = quote(schema_path, safe="/")
    response_data = github_json(
        github_request(
            "GET",
            f"/repos/{quote(repository.owner, safe='')}/"
            f"{quote(repository.name, safe='')}/contents/{path}",
            token=installation_token,
            params={"ref": repository.default_branch or "HEAD"},
        )
    )
    size = response_data.get("size")
    if type(size) is int and size > MAX_OPENAPI_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="OpenAPI files larger than 1 MB are not supported.",
        )
    if response_data.get("type") != "file" or response_data.get("encoding") != "base64":
        raise HTTPException(
            status_code=422,
            detail="The configured OpenAPI path must point to a readable file.",
        )

    content = response_data.get("content")
    if not isinstance(content, str):
        raise HTTPException(
            status_code=422,
            detail="The configured OpenAPI file is too large or unreadable.",
        )
    encoded_content = "".join(content.split())
    if len(encoded_content) > 4 * ((MAX_OPENAPI_FILE_SIZE + 2) // 3):
        raise HTTPException(
            status_code=413,
            detail="OpenAPI files larger than 1 MB are not supported.",
        )
    try:
        decoded = base64.b64decode(encoded_content, validate=True)
    except binascii.Error as error:
        raise HTTPException(
            status_code=502,
            detail="GitHub returned invalid file content.",
        ) from error
    if len(decoded) > MAX_OPENAPI_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="OpenAPI files larger than 1 MB are not supported.",
        )
    try:
        text = decoded.decode("utf-8")
    except UnicodeDecodeError as error:
        raise HTTPException(
            status_code=422,
            detail="The configured OpenAPI file must be UTF-8 encoded.",
        ) from error

    try:
        schema = yaml.load(text, Loader=_NoAliasSafeLoader)
    except (yaml.YAMLError, RecursionError) as error:
        raise HTTPException(
            status_code=422,
            detail="The configured file is not valid JSON or YAML.",
        ) from error
    if not isinstance(schema, dict):
        raise HTTPException(
            status_code=422,
            detail="The configured file must contain an OpenAPI document.",
        )

    version = schema.get("openapi") or schema.get("swagger")
    if (
        not isinstance(version, str)
        or not (re.fullmatch(r"3\.\d+\.\d+", version) or version == "2.0")
        or not isinstance(schema.get("info"), dict)
        or not isinstance(schema.get("paths"), dict)
    ):
        raise HTTPException(
            status_code=422,
            detail="The configured file must be a valid OpenAPI 2.0 or 3.x document.",
        )
    try:
        json.dumps(schema, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as error:
        raise HTTPException(
            status_code=422,
            detail="The OpenAPI document contains unsupported values.",
        ) from error

    commit_response = github_json(
        github_request(
            "GET",
            f"/repos/{quote(repository.owner, safe='')}/"
            f"{quote(repository.name, safe='')}/commits/"
            f"{quote(repository.default_branch or 'HEAD', safe='')}",
            token=installation_token,
        )
    )
    commit_sha = commit_response.get("sha")
    if (
        not isinstance(commit_sha, str)
        or len(commit_sha) != 40
        or any(character not in "0123456789abcdefABCDEF" for character in commit_sha)
    ):
        raise HTTPException(
            status_code=502,
            detail="GitHub returned an invalid commit reference.",
        )

    canonical_schema = json.dumps(
        schema,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    content_hash = hashlib.sha256(canonical_schema).hexdigest()
    return schema, version, commit_sha, content_hash


def capture_initial_snapshot(
    repository: Repository,
    installation_token: str,
    schema_path: str,
) -> RepositorySchemaSnapshot:
    schema, version, commit_sha, content_hash = _openapi_document(
        repository,
        installation_token,
        schema_path,
    )
    return RepositorySchemaSnapshot(
        repository_id=repository.id,
        schema_path=schema_path,
        schema_snapshot=schema,
        content_hash=content_hash,
        schema_version=version,
        source_ref=repository.default_branch,
        source_commit_sha=commit_sha,
    )


def installation_owned_by_user(
    installation: RepositoryInstallation,
    user: User,
) -> bool:
    return installation.user_id == user.id and installation.revoked_at is None
