import time

import jwt
import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.security import decrypt_token, encrypt_token, verify_session_token
from tests.tokens import make_token


def verify(token: str) -> object:
    return verify_session_token(token, get_settings())


def test_valid_token_yields_claims() -> None:
    claims = verify_session_token(make_token(42, "ada", None), get_settings())
    assert (claims.github_id, claims.login, claims.avatar_url) == (42, "ada", None)


def assert_unauthorized(token: str, settings: Settings | None = None) -> AppError:
    with pytest.raises(AppError) as info:
        verify_session_token(token, settings or get_settings())
    assert info.value.code == "unauthorized"
    assert info.value.status == 401
    return info.value


def test_expired_token_is_rejected() -> None:
    assert_unauthorized(make_token(expires_in=-10))


def test_wrong_secret_is_rejected() -> None:
    assert_unauthorized(make_token(secret="another-" + "z" * 64))


def test_garbage_is_rejected() -> None:
    assert_unauthorized("not-a-jwt")


def test_alg_none_is_rejected() -> None:
    claims = {"sub": "1", "login": "x", "exp": int(time.time()) + 60}
    assert_unauthorized(jwt.encode(claims, key=None, algorithm="none"))  # type: ignore[arg-type]


def test_other_hmac_algorithm_is_rejected() -> None:
    claims = {"sub": "1", "login": "x", "exp": int(time.time()) + 60}
    secret = get_settings().auth_secret.get_secret_value()
    assert_unauthorized(jwt.encode(claims, secret, algorithm="HS512"))


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "1", "login": "x"},  # no expiry
        {"login": "x", "exp": int(time.time()) + 60},  # no subject
        {"sub": "1", "exp": int(time.time()) + 60},  # no login
        {"sub": "not-a-number", "login": "x", "exp": int(time.time()) + 60},
        {"sub": "1", "login": "", "exp": int(time.time()) + 60},
        {"sub": "1", "login": 123, "exp": int(time.time()) + 60},  # login must be text
        {"sub": "1", "login": ["x"], "exp": int(time.time()) + 60},
        {"sub": "1", "login": "x", "avatar_url": 5, "exp": int(time.time()) + 60},
    ],
)
def test_missing_or_malformed_claims_are_rejected(claims: dict[str, object]) -> None:
    secret = get_settings().auth_secret.get_secret_value()
    assert_unauthorized(jwt.encode(claims, secret, algorithm="HS256"))


def test_empty_auth_secret_rejects_everything() -> None:
    unconfigured = Settings(auth_secret="")  # type: ignore[arg-type]
    # Even a token that is perfectly valid elsewhere is refused.
    assert_unauthorized(make_token(), unconfigured)


def test_fernet_round_trip() -> None:
    settings = get_settings()
    encrypted = encrypt_token("gho_secret", settings)
    assert encrypted != "gho_secret"
    assert decrypt_token(encrypted, settings) == "gho_secret"


def test_fernet_with_another_key_fails() -> None:
    encrypted = encrypt_token("gho_secret", get_settings())
    other = Settings(fernet_key=Fernet.generate_key().decode())  # type: ignore[arg-type]
    with pytest.raises(RuntimeError):
        decrypt_token(encrypted, other)


def test_encrypting_without_a_configured_key_fails_loudly_not_silently() -> None:
    unconfigured = Settings(fernet_key="")  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="FERNET_KEY"):
        encrypt_token("ghp_secret", unconfigured)
    with pytest.raises(RuntimeError, match="FERNET_KEY"):
        decrypt_token("anything", unconfigured)
