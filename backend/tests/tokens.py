"""Mint session JWTs the way NextAuth will, using the same secret."""

import time

import jwt

from app.core.config import get_settings


def make_token(
    github_id: int = 1001,
    login: str = "octocat",
    avatar_url: str | None = "https://avatars.example/octocat.png",
    *,
    secret: str | None = None,
    expires_in: int = 3600,
) -> str:
    now = int(time.time())
    claims: dict[str, object] = {
        "sub": str(github_id),
        "login": login,
        "iat": now,
        "exp": now + expires_in,
    }
    if avatar_url is not None:
        claims["avatar_url"] = avatar_url
    key = secret if secret is not None else get_settings().auth_secret.get_secret_value()
    return jwt.encode(claims, key, algorithm="HS256")


def auth_headers(**kwargs: object) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(**kwargs)}"}  # type: ignore[arg-type]
