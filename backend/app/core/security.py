"""Session JWT verification and token encryption.

The backend never logs anyone in. NextAuth signs an HS256 JWT with AUTH_SECRET and the
browser sends it as `Authorization: Bearer`. Claims are documented in ADR-0007.
"""

from dataclasses import dataclass

import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.errors import AppError

ALGORITHM = "HS256"


@dataclass(frozen=True)
class SessionClaims:
    github_id: int
    login: str
    avatar_url: str | None


def unauthorized(message: str = "Missing or invalid session token.") -> AppError:
    return AppError("unauthorized", message, 401, {"WWW-Authenticate": "Bearer"})


def verify_session_token(token: str, settings: Settings) -> SessionClaims:
    secret = settings.auth_secret.get_secret_value()
    if not secret:
        # Never verify against an empty key: anyone could then mint a valid token.
        raise unauthorized()
    try:
        # Pinning the algorithm list stops "alg: none" and key-confusion tricks.
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub", "login"]},
        )
        github_id = int(claims["sub"])
        login = claims["login"]
        avatar = claims.get("avatar_url")
    except jwt.ExpiredSignatureError:
        raise unauthorized("Session expired.") from None
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise unauthorized() from None
    if not isinstance(login, str) or not login or not (avatar is None or isinstance(avatar, str)):
        raise unauthorized()
    return SessionClaims(github_id=github_id, login=login, avatar_url=avatar)


def _fernet(settings: Settings) -> Fernet:
    key = settings.fernet_key.get_secret_value()
    if not key:
        raise RuntimeError("FERNET_KEY is not configured.")
    return Fernet(key.encode())


def encrypt_token(plaintext: str, settings: Settings) -> str:
    """Encrypt a GitHub access token for storage in users.encrypted_token."""
    return _fernet(settings).encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str, settings: Settings) -> str:
    try:
        return _fernet(settings).decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        raise RuntimeError("Stored token cannot be decrypted; was FERNET_KEY changed?") from None
