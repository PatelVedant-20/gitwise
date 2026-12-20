"""Repository URLs that try to make the server talk to somewhere other than github.com.

tests/unit/test_repo_schemas.py has the everyday cases. These are the hostile ones. A URL that
passes `parse_github_url` is turned into API calls to api.github.com, so anything that is not
exactly https://github.com/{owner}/{repo} must be refused before a request is made.
"""

import pytest

from app.schemas.repo import RepoCreate, parse_github_url

HOSTILE = [
    # Other schemes
    "http://github.com/pallets/flask",
    "file:///etc/passwd",
    "file://github.com/pallets/flask",
    "ftp://github.com/pallets/flask",
    "gopher://github.com/pallets/flask",
    "javascript:alert(1)//github.com/pallets/flask",
    "data:text/plain,https://github.com/pallets/flask",
    "git://github.com/pallets/flask",
    "ssh://git@github.com/pallets/flask",
    "git@github.com:pallets/flask.git",
    # No scheme, or a scheme-relative URL
    "github.com/pallets/flask",
    "//github.com/pallets/flask",
    "https:github.com/pallets/flask",
    "https:/github.com/pallets/flask",
    "https:///github.com/pallets/flask",
    # Internal and metadata addresses
    "https://localhost/pallets/flask",
    "https://127.0.0.1/pallets/flask",
    "https://0.0.0.0/pallets/flask",
    "https://169.254.169.254/latest/meta-data/",
    "https://[::1]/pallets/flask",
    "https://[::ffff:127.0.0.1]/pallets/flask",
    "https://2130706433/pallets/flask",
    "https://0x7f000001/pallets/flask",
    "https://017700000001/pallets/flask",
    "https://10.0.0.1/pallets/flask",
    # A host that merely contains or starts with github.com
    "https://github.com.evil.example/pallets/flask",
    "https://github.com%2eevil.example/pallets/flask",
    "https://github.com%00.evil.example/pallets/flask",
    "https://github.com%2f@evil.example/pallets/flask",
    "https://evil.example/https://github.com/pallets/flask",
    "https://evil.example#@github.com/pallets/flask",
    "https://evil.example?@github.com/pallets/flask",
    "https://evil.example\\.github.com/pallets/flask",
    "https://evil.example:80@github.com/pallets/flask",
    "https://github.com:@evil.example/pallets/flask",
    # Look-alike and encoded hosts
    "https://github\u3002com/pallets/flask",  # ideographic full stop
    "https://github\uff0ecom/pallets/flask",  # fullwidth full stop
    "https://g\u0456thub.com/pallets/flask",  # Cyrillic i
    "https://githu\u0432.com/pallets/flask",
    "https://\uff47ithub.com/pallets/flask",  # fullwidth g
    "https://xn--github-com.example/pallets/flask",
    "https://github.com\u2215evil.example/pallets/flask",  # division slash
    "https://github.com\u2024evil/pallets/flask",
    "https://%67ithub.com/pallets/flask",
    "https://github.com%0d%0aHost:evil.example/pallets/flask",
    # Control characters, spaces and tricks inside a valid-looking URL
    "https://github.com/pallets/flask\nHost: evil.example",
    "https://github.com/pal\tlets/flask",
    "https://github.com/pallets/flask\x00",
    "\x00https://github.com/pallets/flask",
    "https://github.com/pallets/flask evil",
    "https://github.com/pallets/../../etc/passwd",
    "https://github.com/pallets/..%2f..%2fetc",
    "https://github.com/..%2f/flask",
    "https://github.com/%2e%2e/flask",
    "https://github.com/pallets/%2e%2e",
    "https://github.com/pallets/flask%2f..%2f..",
    "https://github.com/pallets%2fflask",
    "https://github.com/pallets/fl\u0430sk",  # Cyrillic a in the repo name
    "https://github.com/p\u0430llets/flask",
    "https://github.com/" + "a" * 40 + "/flask",  # Owner longer than GitHub allows
    "https://github.com/pallets/" + "f" * 101,  # Repo longer than GitHub allows
    "https://github.com/a--/",
    "https://github.com/-a/flask",
    "https://github.com/a/b" + "\u202e" + "c",  # Right-to-left override
    "https://github.com/pallets/flask" + "\u200b",  # Zero-width space
    "",
    " ",
    "https://",
    "https://github.com:",
]


@pytest.mark.parametrize("url", HOSTILE)
def test_a_hostile_url_is_refused(url: str) -> None:
    with pytest.raises(ValueError):
        parse_github_url(url)
    with pytest.raises(ValueError):
        RepoCreate(url=url)


def test_a_huge_url_is_refused_quickly() -> None:
    with pytest.raises(ValueError):
        parse_github_url("https://github.com/a/" + "b" * 5_000_000)


@pytest.mark.parametrize(
    "url",
    [
        "HTTPS://github.com/pallets/flask",
        "https://GITHUB.COM/pallets/flask",
        "  https://github.com/pallets/flask  ",
        "https://github.com/pallets/flask\r\n",  # Trimmed, and the URL is rebuilt anyway
        "https://github.com/pallets/flask?next=https://evil.example",
        "https://github.com/pallets/flask#https://evil.example",
        "https://github.com/pallets/flask/tree/https://evil.example",
    ],
)
def test_what_is_accepted_always_comes_out_as_the_canonical_github_url(url: str) -> None:
    """Whatever surrounds a valid repository, the stored and requested URL is rebuilt from the
    owner and name alone: nothing from the query, fragment or extra path survives."""
    assert RepoCreate(url=url).url == "https://github.com/pallets/flask"
