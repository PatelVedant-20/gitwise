import pytest
from pydantic import ValidationError

from app.schemas.repo import RepoCreate, parse_github_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/pallets/flask", ("pallets", "flask")),
        ("https://github.com/pallets/flask/", ("pallets", "flask")),
        ("https://github.com/pallets/flask.git", ("pallets", "flask")),
        ("https://github.com/pallets/flask.git/", ("pallets", "flask")),
        ("https://github.com/pallets/flask/tree/main/src/flask", ("pallets", "flask")),
        ("https://github.com/pallets/flask/blob/main/README.md", ("pallets", "flask")),
        ("https://github.com/pallets/flask?tab=readme#install", ("pallets", "flask")),
        ("  https://github.com/pallets/flask  ", ("pallets", "flask")),
        ("https://GitHub.com/pallets/flask", ("pallets", "flask")),
        ("https://github.com/vercel/next.js", ("vercel", "next.js")),
        ("https://github.com/a/b_c-d.e", ("a", "b_c-d.e")),
    ],
)
def test_accepts_and_normalizes(url: str, expected: tuple[str, str]) -> None:
    assert parse_github_url(url) == expected
    assert RepoCreate(url=url).url == f"https://github.com/{expected[0]}/{expected[1]}"


@pytest.mark.parametrize(
    "url",
    [
        # Lookalike and wrong hosts.
        "https://github.com.evil.com/pallets/flask",
        "https://evilgithub.com/pallets/flask",
        "https://www.github.com/pallets/flask",
        "https://github.com./pallets/flask",
        "https://gist.github.com/pallets/flask",
        "https://api.github.com/repos/pallets/flask",
        "https://example.com/github.com/pallets/flask",
        # Userinfo, port and backslash tricks.
        "https://github.com@evil.com/pallets/flask",
        "https://evil.com@github.com/pallets/flask",
        "https://user:pass@github.com/pallets/flask",
        "https://github.com:8443/pallets/flask",
        "https://github.com:443/pallets/flask",
        "https://evil.com\\@github.com/pallets/flask",
        "https://github.com\\.evil.com/pallets/flask",
        # Schemes.
        "http://github.com/pallets/flask",
        "ftp://github.com/pallets/flask",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "git@github.com:pallets/flask.git",
        "//github.com/pallets/flask",
        "github.com/pallets/flask",
        # Missing owner or repo.
        "https://github.com",
        "https://github.com/",
        "https://github.com/pallets",
        "https://github.com/pallets/",
        "https://github.com//flask",
        "https://github.com/pallets//flask",
        "https://github.com/pallets/.git",
        # Invalid names.
        "https://github.com/-bad/flask",
        "https://github.com/pallets/..",
        "https://github.com/pal%6cets/flask",
        "https://github.com/pallets/fla sk",
        "https://github.com/pallets/fl\x00ask",
        "",
        "   ",
        "not a url",
    ],
)
def test_rejects(url: str) -> None:
    with pytest.raises(ValueError):
        parse_github_url(url)
    with pytest.raises(ValidationError):
        RepoCreate(url=url)


def test_owner_and_name_round_trip() -> None:
    assert RepoCreate(url="https://github.com/pallets/flask.git").owner_and_name == (
        "pallets",
        "flask",
    )
