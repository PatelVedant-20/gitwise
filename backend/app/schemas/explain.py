"""Request and response of the file explanation endpoint."""

from datetime import datetime

from pydantic import BaseModel, Field


class ExplainRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1024, description="Path of the file in the repo.")


class ExplainOut(BaseModel):
    path: str
    explanation: str = Field(description="A short plain-text explanation written by a model.")
    model: str = Field(description="The model that wrote it.")
    cached: bool = Field(description="True if it was written earlier and not asked for again.")
    generated_at: datetime | None
