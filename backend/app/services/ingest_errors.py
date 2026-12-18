"""Failures an ingestion run can end with. Kept apart so services can raise them freely."""

from app.core.errors import AppError


class RetryableError(Exception):
    """A temporary failure (a rate limit, a dropped connection). The task retries it."""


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
    if isinstance(exc, RetryableError):
        return "temporarily_unavailable", "A service we depend on is busy. Please try again later."
    return "internal_error", "Indexing failed unexpectedly. Please try again."
