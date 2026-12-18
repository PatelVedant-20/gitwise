"""OpenAPI `responses=` helpers, so every error shape shows up in the schema."""

from typing import Any

from app.schemas.common import ErrorResponse

_DESCRIPTIONS = {
    401: "Missing or invalid session token (`unauthorized`).",
    404: "Not found (`not_found`, `repo_not_found`).",
    409: "Conflict (`analysis_in_progress`, `repo_not_ready`).",
    422: (
        "Validation failed (`validation_error`, `invalid_path`, `invalid_expand`, "
        "`repo_too_large`, `repo_empty`)."
    ),
    429: "Rate limit or daily quota reached (`rate_limited`, `quota_exceeded`).",
    403: "Not allowed (`repo_private`).",
    502: "GitHub failed (`github_unavailable`).",
    503: "Temporarily unavailable (`github_rate_limited`, `queue_unavailable`).",
}


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {
        status: {"model": ErrorResponse, "description": _DESCRIPTIONS[status]}
        for status in statuses
    }
