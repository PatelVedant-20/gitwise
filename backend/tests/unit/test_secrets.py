import json
import logging

import pytest

from app.analysis.secrets import MAX_FINDINGS_PER_FILE, scan_text
from tests.sample_repo import FAKE_PASSWORD, fake_secrets

SECRETS = fake_secrets()


def found(text: str, path: str = "f.py") -> list[tuple[int, str]]:
    return [(f.line, f.type) for f in scan_text(path, text)]


@pytest.mark.parametrize("kind", sorted(SECRETS))
def test_each_known_format_is_found_with_its_line_and_type(kind: str) -> None:
    text = f"line one\nline two\nvalue = '{SECRETS[kind]}'\nline four\n"
    assert found(text) == [(3, kind)]


def test_the_value_is_never_in_a_finding() -> None:
    text = "\n".join(f"x{i} = '{value}'" for i, value in enumerate(SECRETS.values()))
    findings = scan_text("secrets.py", text)
    assert len(findings) == len(SECRETS)
    dumped = json.dumps([f.model_dump() for f in findings]) + repr(findings) + str(findings)
    for value in SECRETS.values():
        assert value not in dumped
    assert set(findings[0].model_dump()) == {"path", "line", "type"}  # No field could hold it


def test_the_value_is_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    scan_text("a.py", f"token = '{SECRETS['github_token']}'\npassword = '{FAKE_PASSWORD}'\n")
    assert SECRETS["github_token"] not in caplog.text and FAKE_PASSWORD not in caplog.text


def test_line_numbers_are_one_based_and_survive_crlf_and_blank_lines() -> None:
    assert found(f"\n\n\nk = '{SECRETS['aws_access_key']}'") == [(4, "aws_access_key")]
    assert found(f"a\nk = '{SECRETS['aws_access_key']}'\n", "x.txt") == [(2, "aws_access_key")]


def test_two_secrets_on_different_lines_and_one_line_with_two_types() -> None:
    both = f"{SECRETS['aws_access_key']} {SECRETS['github_token']}"
    assert found(both) == [(1, "aws_access_key"), (1, "github_token")]
    assert found(f"a = '{SECRETS['npm_token']}'\nb = '{SECRETS['slack_token']}'") == [
        (1, "npm_token"),
        (2, "slack_token"),
    ]


def test_the_same_secret_twice_on_one_line_is_one_finding() -> None:
    value = SECRETS["aws_access_key"]
    assert found(f"{value} {value}") == [(1, "aws_access_key")]


# ---- generic assignments ---------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        f'DB_PASSWORD = "{FAKE_PASSWORD}"',
        f"password: '{FAKE_PASSWORD}'",
        f'"api_key": "{FAKE_PASSWORD}"',
        f"client_secret = '{FAKE_PASSWORD}'",
        f'AUTH_TOKEN="{FAKE_PASSWORD}"',
        f'config.secret = "{FAKE_PASSWORD}"',
        f"PRIVATE_KEY: '{FAKE_PASSWORD}'",
    ],
)
def test_hardcoded_secret_assignments(line: str) -> None:
    assert found(line) == [(1, "generic_secret")]


@pytest.mark.parametrize(
    "line",
    [
        'password = "changeme"',
        'password = "your-password-here"',
        'api_key = "<your api key>"',
        'api_key = "${API_KEY}"',
        'secret = "{{ secret }}"',
        'password = "xxxxxxxxxxxx"',
        'password = "************"',
        'secret = "example-secret-value"',
        'password = "REDACTED_VALUE"',
        'password = "short"',  # Under 8 characters
        "password = os.environ['PASSWORD']",
        "password = getpass.getpass()",
        "password_field = form.password",
        "# set the password in .env",
        'label = "Enter your password"',
        'token_type = "bearer-token-type"',
    ],
)
def test_placeholders_and_lookups_are_not_secrets(line: str) -> None:
    assert found(line) == []


def test_a_specific_match_suppresses_the_generic_one_on_the_same_line() -> None:
    assert found(f'GITHUB_TOKEN = "{SECRETS["github_token"]}"') == [(1, "github_token")]


# ---- robustness ------------------------------------------------------------------------


def test_clean_code_has_no_findings() -> None:
    code = "def add(a, b):\n    return a + b\n\nTOKEN_URL = 'https://example.com/token'\n"
    assert found(code) == []
    assert found("") == [] and found("\n\n") == []


def test_very_long_lines_are_skipped() -> None:
    assert found("x" * 5000 + SECRETS["aws_access_key"]) == []


def test_findings_per_file_are_capped() -> None:
    text = "\n".join(f"k{i} = '{SECRETS['aws_access_key']}'" for i in range(100))
    assert len(scan_text("many.py", text)) == MAX_FINDINGS_PER_FILE


HOSTILE_LINES = [
    "A" * 1900,
    "password" * 240,
    "password" + "=" * 1900,
    "password_" * 200 + '= "',
    "api_key" + " " * 1900,
    "x" * 1000 + "password" + "x" * 900,
    "xox" + "-" * 1900,
    "ghp_" + "a" * 1900,
    "github_pat_" + "a" * 1900,
    "AKIA" + "A" * 1900,
    "SG." + "a" * 1900,
    '"' * 1900,
    "-----BEGIN " + "A" * 1900,
]


@pytest.mark.parametrize("line", HOSTILE_LINES, ids=lambda line: line[:12])
def test_matching_is_linear_on_hostile_lines(line: str) -> None:
    """A repository must not be able to stall ingestion with one crafted file."""
    import time

    text = "\n".join([line] * 250)  # About 475 KB: the largest file the filter lets through
    started = time.perf_counter()
    scan_text("evil.txt", text)
    assert time.perf_counter() - started < 1.5


def test_prefix_lookalikes_are_not_matched() -> None:
    assert found("AKIA123") == [] and found("ghp_short") == [] and found("sk_live_tiny") == []
    assert found("BEGIN PRIVATE KEY") == []  # Needs the dashes
