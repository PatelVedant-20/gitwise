from pydantic import BaseModel


class StatusOut(BaseModel):
    status: str


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    """The body of every non-2xx response. Documented in OpenAPI via `responses=`."""

    error: ErrorBody
