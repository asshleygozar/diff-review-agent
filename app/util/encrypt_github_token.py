import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def _cipher() -> Fernet:
    key_material = hashlib.sha256(
        b"schema-guard-github-oauth-token:" + settings.SESSION_SECRET.encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key_material))


def encrypt_github_access_token(access_token: str) -> str:
    return _cipher().encrypt(access_token.encode("utf-8")).decode("ascii")


def decrypt_github_access_token(encrypted_token: str) -> str:
    try:
        return _cipher().decrypt(encrypted_token.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, UnicodeEncodeError) as error:
        raise ValueError("Stored GitHub credential is invalid.") from error
