"""Embedding stand-ins for tests. Nothing here touches the network."""

from types import SimpleNamespace
from typing import Any

from app.db.seed import fake_embedding
from app.services.embeddings import Vector
from app.services.throttle import ThrottleError


class FakeEmbeddingProvider:
    """Satisfies EmbeddingProvider. A text always maps to the same unit vector.

    `fail_after` makes the provider raise ThrottleError once that many documents have been
    embedded, which is how a quota stop in the middle of a repository is simulated. Set it
    back to None to "reset the quota".
    """

    def __init__(
        self,
        fail_after: int | None = None,
        retry_after: float = 30.0,
        bucket: str | None = None,
    ) -> None:
        self.fail_after = fail_after
        self.retry_after = retry_after
        self.bucket = bucket
        self.documents: list[str] = []
        self.queries: list[str] = []
        self.batches: list[int] = []

    async def embed_documents(self, texts: list[str]) -> list[Vector]:
        if self.fail_after is not None and len(self.documents) + len(texts) > self.fail_after:
            raise ThrottleError("gemini-embed", self.retry_after, self.bucket)
        self.documents.extend(texts)
        self.batches.append(len(texts))
        return [fake_embedding(text) for text in texts]

    async def embed_query(self, text: str) -> Vector:
        self.queries.append(text)
        return fake_embedding(text)


def embedding_response(vectors: list[Any], *, order: list[int] | None = None) -> Any:
    """What litellm.aembedding returns: .data rows with an index, and .usage."""
    rows = [{"index": i, "embedding": vector} for i, vector in enumerate(vectors)]
    if order is not None:
        rows = [rows[i] for i in order]
    return SimpleNamespace(data=rows, usage=SimpleNamespace(prompt_tokens=len(vectors)))


class FakeEmbedder:
    """A scripted litellm.aembedding. Each call takes the next item of `script`.

    An item is an exception to raise, or None to answer with a valid vector per input text.
    When the script runs out, calls succeed.
    """

    def __init__(self, script: list[Exception | None] | None = None, size: int = 768) -> None:
        self.script = list(script or [])
        self.size = size
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        step = self.script.pop(0) if self.script else None
        if step is not None:
            raise step
        # Deliberately not unit length: the provider must normalise.
        return embedding_response([[3.0, 4.0] + [0.0] * (self.size - 2) for _ in kwargs["input"]])
