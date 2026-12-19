"""Cross-cutting contract: one error shape everywhere, and a complete OpenAPI schema."""

import json

import pytest
import redis.asyncio as aioredis
from fastapi import FastAPI
from httpx import AsyncClient

from tests.github_mocks import mock_github
from tests.tokens import auth_headers, make_token

HEADERS = auth_headers(github_id=701, login="contract")


def assert_error_shape(response_json: object) -> None:
    assert isinstance(response_json, dict)
    assert set(response_json) == {"error"}
    error = response_json["error"]
    assert set(error) == {"code", "message"}
    assert isinstance(error["code"], str) and error["code"]
    assert isinstance(error["message"], str) and error["message"]


async def test_every_error_kind_uses_the_standard_body(
    app: FastAPI, client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("nope")

    cases: list[tuple[int, str]] = []

    # 401: no token, and a bad token.
    response = await client.get("/api/v1/me")
    cases.append((response.status_code, response.text))
    response = await client.get("/api/v1/me", headers={"Authorization": "Bearer junk"})
    cases.append((response.status_code, response.text))
    # 404: unknown route, unknown resource.
    response = await client.get("/api/v1/nope")
    cases.append((response.status_code, response.text))
    response = await client.get("/api/v1/repos/424242", headers=HEADERS)
    cases.append((response.status_code, response.text))
    # 405.
    response = await client.delete("/api/v1/health")
    cases.append((response.status_code, response.text))
    # 422: malformed body, wrong type, bad URL.
    response = await client.post("/api/v1/repos", content=b"{", headers=HEADERS)
    cases.append((response.status_code, response.text))
    response = await client.post("/api/v1/repos", json={"url": 5}, headers=HEADERS)
    cases.append((response.status_code, response.text))
    response = await client.post("/api/v1/repos", json={"url": "ftp://x"}, headers=HEADERS)
    cases.append((response.status_code, response.text))
    # 422 from GitHub data, 429 from the limiter, 500 from a bug.
    with mock_github(size_kb=10**7):
        response = await client.post(
            "/api/v1/repos", json={"url": "https://github.com/pallets/flask"}, headers=HEADERS
        )
    cases.append((response.status_code, response.text))
    response = await client.get("/boom")
    cases.append((response.status_code, response.text))
    # 503 from /ready with Redis down.
    app.state.redis = aioredis.from_url("redis://localhost:1/0")
    response = await client.get("/api/v1/ready")
    cases.append((response.status_code, response.text))

    assert [status for status, _ in cases] == [
        401,
        401,
        404,
        404,
        405,
        422,
        422,
        422,
        422,
        500,
        503,
    ]
    for _, text in cases:
        assert_error_shape(json.loads(text))


async def test_rate_limited_error_has_the_standard_body(client: AsyncClient) -> None:
    with mock_github(size_kb=10**7):
        for _ in range(6):
            response = await client.post(
                "/api/v1/repos", json={"url": "https://github.com/pallets/flask"}, headers=HEADERS
            )
    assert response.status_code == 429
    assert_error_shape(response.json())


async def test_error_codes_are_stable_strings(client: AsyncClient) -> None:
    # The frontend switches on `code`, so the exact values are part of the contract.
    assert (await client.get("/api/v1/me")).json()["error"]["code"] == "unauthorized"
    assert (await client.get("/api/v1/repos/1", headers=HEADERS)).json()["error"]["code"] == (
        "not_found"
    )
    bad = await client.post("/api/v1/repos", json={"url": "x"}, headers=HEADERS)
    assert bad.json()["error"]["code"] == "validation_error"


async def test_expired_token_message_does_not_change_the_code(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {make_token(expires_in=-60)}"}
    )
    assert response.json()["error"]["code"] == "unauthorized"


async def test_import_publishes_a_task_to_the_ingest_queue(
    client: AsyncClient, redis_client: aioredis.Redis
) -> None:
    """No override here: the real Celery publisher writes to the (test) Redis broker."""
    with mock_github():
        response = await client.post(
            "/api/v1/repos", json={"url": "https://github.com/pallets/flask"}, headers=HEADERS
        )
    assert response.status_code == 202
    assert await redis_client.llen("ingest") == 1
    message = json.loads((await redis_client.lrange("ingest", 0, 0))[0])
    assert message["headers"]["task"] == "ingest_repo"
    assert message["headers"]["argsrepr"] == f"[{response.json()['job_id']}]"


EXPECTED_OPERATIONS = {
    ("get", "/api/v1/health"),
    ("get", "/api/v1/ready"),
    ("get", "/api/v1/me"),
    ("post", "/api/v1/repos"),
    ("get", "/api/v1/repos"),
    ("get", "/api/v1/repos/{repo_id}"),
    ("delete", "/api/v1/repos/{repo_id}"),
    ("get", "/api/v1/jobs/{job_id}"),
    ("get", "/api/v1/jobs/{job_id}/events"),
    ("get", "/api/v1/repos/{repo_id}/tree"),
    ("get", "/api/v1/repos/{repo_id}/files"),
    ("get", "/api/v1/repos/{repo_id}/graph"),
    ("get", "/api/v1/repos/{repo_id}/summary"),
    ("get", "/api/v1/repos/{repo_id}/architecture"),
    ("get", "/api/v1/repos/{repo_id}/analysis"),
    ("post", "/api/v1/repos/{repo_id}/analysis"),
    ("post", "/api/v1/repos/{repo_id}/chat"),
    ("get", "/api/v1/repos/{repo_id}/chat/sessions"),
    ("get", "/api/v1/repos/{repo_id}/chat/sessions/{session_id}/messages"),
    ("post", "/api/v1/repos/{repo_id}/explain"),
}


@pytest.fixture
def schema(app: FastAPI) -> dict[str, dict[str, dict[str, object]]]:
    return app.openapi()  # type: ignore[return-value]


def test_openapi_lists_every_endpoint_under_api_v1(
    schema: dict[str, dict[str, dict[str, object]]],
) -> None:
    operations = {(method, path) for path, ops in schema["paths"].items() for method in ops}
    assert operations == EXPECTED_OPERATIONS


def test_chat_event_payloads_are_in_the_schema(
    schema: dict[str, dict[str, dict[str, object]]],
) -> None:
    """A stream has no typed body, so the event data types are published as components."""
    components: dict[str, dict[str, object]] = schema["components"]["schemas"]  # type: ignore[assignment]
    for name in ("TokenEvent", "CitationsEvent", "DoneEvent", "ErrorEvent", "CitationOut"):
        assert name in components, name
    assert set(components["DoneEvent"]["properties"]) >= {  # type: ignore[call-overload]
        "session_id",
        "message_id",
        "model",
        "tokens_in",
        "tokens_out",
    }


def test_openapi_responses_are_all_typed(schema: dict[str, dict[str, dict[str, object]]]) -> None:
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            responses: dict[str, dict[str, object]] = operation["responses"]  # type: ignore[assignment]
            for status, response in responses.items():
                if status == "204":  # No content by definition.
                    continue
                content = response.get("content", {})
                assert content, f"{method} {path} {status} has no typed body"
                media_type = (
                    "text/event-stream" if "text/event-stream" in content else "application/json"
                )
                body_schema = content[media_type]["schema"]  # type: ignore[index]
                assert body_schema, f"{method} {path} {status} has an empty schema"
                if status.startswith(("4", "5")):
                    assert body_schema["$ref"].endswith("/ErrorResponse"), (  # type: ignore[index]
                        f"{method} {path} {status} is not documented as ErrorResponse"
                    )


def test_openapi_declares_bearer_auth_and_202_for_import(
    schema: dict[str, dict[str, dict[str, object]]],
) -> None:
    import_op = schema["paths"]["/api/v1/repos"]["post"]
    assert {"200", "202"} <= set(import_op["responses"])  # type: ignore[arg-type]
    assert import_op["security"]


def test_every_authenticated_endpoint_documents_401(
    schema: dict[str, dict[str, dict[str, object]]],
) -> None:
    public = {"/api/v1/health", "/api/v1/ready"}
    for path, operations in schema["paths"].items():
        if path in public:
            continue
        for method, operation in operations.items():
            assert "401" in operation["responses"], f"{method} {path} does not document 401"  # type: ignore[operator]
