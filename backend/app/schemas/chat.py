"""Chat request and the payloads of the server-sent events it answers with."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ChatRequest(BaseModel):
    session_id: int | None = Field(
        default=None,
        ge=1,
        le=2**31 - 1,
        description="Continue this conversation. Omit it to start a new one.",
    )
    message: Message


class CitationOut(BaseModel):
    """A place in the repository the answer relies on. Lines are 1-based and inclusive."""

    path: str
    start_line: int
    end_line: int


class TokenEvent(BaseModel):
    """`event: token` - the next piece of the answer."""

    text: str


class CitationsEvent(BaseModel):
    """`event: citations` - sent once, after the last token."""

    citations: list[CitationOut]


class DoneEvent(BaseModel):
    """`event: done` - the answer is complete and saved."""

    session_id: int
    message_id: int
    content: str = Field(
        description=(
            "The saved answer. It equals the streamed text except that citations were "
            "checked: valid ones are written as [path:Lstart-Lend] and invalid ones removed. "
            "Replace the streamed text with this."
        )
    )
    model: str
    tokens_in: int
    tokens_out: int


class ErrorEvent(BaseModel):
    """`event: error` - the stream ends here. Switch on `code`, not `message`."""

    code: str
    message: str


class ChatSessionOut(BaseModel):
    """One conversation in a repository, as listed in the sidebar."""

    id: int
    title: str = Field(description="The first question, shortened.")
    created_at: datetime
    last_message_at: datetime


class ChatMessageOut(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    citations: list[CitationOut] = Field(
        description="Validated citations of an answer. Empty for questions."
    )
    created_at: datetime


class ChatHistoryOut(BaseModel):
    """A conversation with its messages, oldest first."""

    session: ChatSessionOut
    messages: list[ChatMessageOut]
