"""Failures an ingestion run can end with. Kept apart so services can raise them freely."""

from app.core.errors import AppError


class RetryableError(Exception):
    """A temporary failure (a rate limit, a dropped connection). The task retries it."""


class EmbeddingStageError(RetryableError):
    """Embedding failed for a reason other than quota. The parsed index is untouched."""


class QuotaPaused(Exception):
    """The embedding quota is used up. Not a failure: the task comes back after `retry_after`."""

    def __init__(
        self, retry_after: float, embedded: int, total: int, reason: str | None = None
    ) -> None:
        super().__init__(f"embedding paused for {retry_after:.0f}s at {embedded}/{total}")
        self.retry_after = retry_after
        # Which limit ran out: "rpd" (the free daily limit), "rpm", "tpm", "provider" (the
        # provider said to wait) or None when unknown.
        self.reason = reason
        self.embedded = embedded
        self.total = total


class IngestError(Exception):
    """A failure with a message that is safe to show to the user."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def describe_failure(exc: BaseException) -> tuple[str, str]:
    """(error_code, user-safe message) for any exception. Never uses str(exc) of unknown errors."""
    if isinstance(exc, IngestError):
        return exc.code, exc.message
    if isinstance(exc, AppError):  # Already written for users, for example GitHub errors.
        return exc.code, exc.message
    if isinstance(exc, EmbeddingStageError):
        return (
            "embedding_failed",
            "The code is indexed and can be browsed, but search could not be prepared. "
            "Try importing it again later.",
        )
    if isinstance(exc, RetryableError):
        return "temporarily_unavailable", "A service we depend on is busy. Please try again later."
    return "internal_error", "Indexing failed unexpectedly. Please try again."
