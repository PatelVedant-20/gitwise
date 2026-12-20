"""Every route needs a session, and bad input is refused cleanly instead of reaching the code.

The route list comes from the app's own OpenAPI document, so a route added later is checked
without anyone remembering to add it here.
"""

import re
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.tokens import auth_headers, make_token

# The only routes that answer without a session: the liveness and readiness probes.
PUBLIC = {("get", "/api/v1/health"), ("get", "/api/v1/ready")}
STREAMS = {"/api/v1/jobs/{job_id}/events"}


def operations(app: FastAPI) -> list[tuple[str, str, dict[str, Any]]]:
    found = []
    for path, methods in app.openapi()["paths"].items():
        for method, spec in methods.items():
            found.append((method, path, spec))
    return found


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def body_for(method: str) -> dict[str, Any]:
    # An empty JSON body is invalid for every POST. A 401 first shows the session is checked
    # before the body is.
    return {"json": {}} if method in {"post", "put", "patch"} else {}


def test_the_spec_lists_the_routes_this_file_expects(app: FastAPI) -> None:
    """If this fails, a route was added or removed: decide whether it needs a session."""
    found = {(method, path) for method, path, _ in operations(app)}
    assert PUBLIC <= found
    assert len(found) >= 17
    for method, path, spec in operations(app):
        if (method, path) in PUBLIC:
            assert "security" not in spec, f"{method} {path} is public but declares security"
        else:
            assert spec.get("security"), f"{method} {path} does not declare a session"


async def test_every_route_but_the_probes_refuses_a_request_without_a_session(
    app: FastAPI, client: AsyncClient
) -> None:
    for method, path, _ in operations(app):
        if (method, path) in PUBLIC:
            continue
        response = await client.request(method, concrete(path), **body_for(method))
        assert response.status_code == 401, f"{method.upper()} {path}: {response.status_code}"
        assert response.json()["error"]["code"] == "unauthorized"


async def test_every_route_refuses_a_forged_expired_or_malformed_session(
    app: FastAPI, client: AsyncClient
) -> None:
    bad = {
        "garbage": "Bearer not-a-token",
        "expired": f"Bearer {make_token(expires_in=-60)}",
        "wrong key": f"Bearer {make_token(secret='z' * 64)}",
        "empty": "Bearer ",
        "basic scheme": f"Basic {make_token()}",
        "token only": make_token(),
    }
    for method, path, _ in operations(app):
        if (method, path) in PUBLIC:
            continue
        for label, header in bad.items():
            response = await client.request(
                method, concrete(path), headers={"Authorization": header}, **body_for(method)
            )
            assert response.status_code == 401, f"{method.upper()} {path} with {label}"


async def test_the_probes_need_no_session_and_leak_nothing(client: AsyncClient) -> None:
    for path in ("/api/v1/health", "/api/v1/ready"):
        response = await client.get(path)
        assert response.status_code == 200
        assert set(response.json()) == {"status"}


@pytest.mark.parametrize("repo_id", ["99999999999999999999", "-1", "0", "1.5", "abc", "%00"])
async def test_a_bad_or_out_of_range_id_is_4xx_never_a_500(
    app: FastAPI, client: AsyncClient, repo_id: str
) -> None:
    """Postgres integers are 32 bit: a huge id must not reach the query and crash it."""
    headers = auth_headers(github_id=6001, login="prober")
    for method, path, _ in operations(app):
        if "{repo_id}" not in path or method != "get" or path.endswith("/events"):
            continue
        url = path.replace("{repo_id}", repo_id)
        url = re.sub(r"\{[^}]+\}", "1", url)
        response = await client.get(url, headers=headers)
        assert 400 <= response.status_code < 500, f"GET {url}: {response.status_code}"


async def test_a_huge_job_id_is_4xx_never_a_500(client: AsyncClient) -> None:
    headers = auth_headers(github_id=6002, login="prober")
    response = await client.get("/api/v1/jobs/99999999999999999999", headers=headers)
    assert 400 <= response.status_code < 500


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": ""},
        {"message": "   "},
        {"message": "x" * 4001},
        {"message": 123},
        {"message": ["a"]},
        {"message": None},
        {"message": "hi", "session_id": "abc"},
        {"message": "hi", "session_id": 1.5},
        {"message": "hi", "session_id": [1]},
    ],
)
async def test_a_bad_chat_body_is_422(client: AsyncClient, body: dict[str, Any]) -> None:
    headers = auth_headers(github_id=6003, login="chatter")
    response = await client.post("/api/v1/repos/1/chat", json=body, headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("url", [None, 5, ["https://github.com/a/b"], {"u": 1}, "", " "])
async def test_a_bad_import_body_is_422(client: AsyncClient, url: object) -> None:
    headers = auth_headers(github_id=6004, login="importer")
    response = await client.post("/api/v1/repos", json={"url": url}, headers=headers)
    assert response.status_code == 422


async def test_malformed_or_missing_json_is_422(client: AsyncClient) -> None:
    headers = auth_headers(github_id=6005, login="importer")
    for content in (b"{not json", b"", b"[]", b'"a string"', b"null"):
        response = await client.post(
            "/api/v1/repos",
            content=content,
            headers={**headers, "Content-Type": "application/json"},
        )
        assert response.status_code == 422, content
    form = await client.post(
        "/api/v1/repos", data={"url": "https://github.com/a/b"}, headers=headers
    )
    assert form.status_code == 422


async def test_an_enormous_import_url_is_refused_before_any_work(client: AsyncClient) -> None:
    headers = auth_headers(github_id=6006, login="importer")
    url = "https://github.com/a/" + "b" * 2_000_000
    response = await client.post("/api/v1/repos", json={"url": url}, headers=headers)
    assert response.status_code == 422


async def test_unknown_body_fields_cannot_set_server_side_values(client: AsyncClient) -> None:
    """A client cannot choose its own user id, status or size by adding fields."""
    headers = auth_headers(github_id=6007, login="importer")
    response = await client.post(
        "/api/v1/repos",
        json={"url": "not a url", "user_id": 1, "status": "ready", "size_kb": 1},
        headers=headers,
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("query", "status"),
    [
        ("limit=0", 422),
        ("limit=101", 422),
        ("limit=-1", 422),
        ("limit=abc", 422),
        ("offset=-1", 422),
        ("offset=99999999999999999999", None),
        ("limit=1&limit=2", None),
        ("limit[]=1", None),
    ],
)
async def test_paging_parameters_are_bounded(
    client: AsyncClient, query: str, status: int | None
) -> None:
    headers = auth_headers(github_id=6008, login="pager")
    response = await client.get(f"/api/v1/repos?{query}", headers=headers)
    if status is None:
        assert response.status_code < 500
    else:
        assert response.status_code == status


async def test_errors_never_echo_a_stack_trace_or_the_secret(client: AsyncClient) -> None:
    headers = auth_headers(github_id=6009, login="prober")
    response = await client.get("/api/v1/repos/abc/tree", headers=headers)
    text = response.text
    assert "Traceback" not in text and 'File "' not in text
    assert "AUTH_SECRET" not in text


async def test_a_method_the_route_does_not_offer_is_405(client: AsyncClient) -> None:
    headers = auth_headers(github_id=6010, login="prober")
    for method, path in (("put", "/api/v1/repos"), ("patch", "/api/v1/me"), ("post", "/api/v1/me")):
        response = await client.request(method, path, headers=headers)
        assert response.status_code == 405


@pytest.mark.parametrize("session_id", [0, -1, 2**31, 99999999999999999999])
async def test_an_out_of_range_chat_session_id_is_422(client: AsyncClient, session_id: int) -> None:
    headers = auth_headers(github_id=6011, login="chatter")
    response = await client.post(
        "/api/v1/repos/1/chat", json={"message": "hi", "session_id": session_id}, headers=headers
    )
    assert response.status_code == 422
