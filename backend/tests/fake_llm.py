"""A scripted stand-in for litellm.acompletion. It never touches the network."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from litellm import exceptions as lx


def rate_limit_error(model: str = "m") -> Exception:
    return lx.RateLimitError("quota exceeded for key AIza-secret", llm_provider="p", model=model)


def unavailable_error(model: str = "m") -> Exception:
    return lx.ServiceUnavailableError("overloaded", llm_provider="p", model=model)


def bad_request_error(model: str = "m") -> Exception:
    return lx.BadRequestError("bad prompt", llm_provider="p", model=model)


def chunk(text: str | None = None, usage: tuple[int, int] | None = None) -> Any:
    choices = [] if text is None else [SimpleNamespace(delta=SimpleNamespace(content=text))]
    counts = (
        None
        if usage is None
        else SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1])
    )
    return SimpleNamespace(choices=choices, usage=counts)


def response(text: str, usage: tuple[int, int] | None = (10, 5)) -> Any:
    counts = (
        None
        if usage is None
        else SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1])
    )
    message = SimpleNamespace(content=text)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=counts)


class FakeStream:
    """An async iterator like LiteLLM's, with aclose() so cancellation can be checked."""

    def __init__(self, chunks: list[Any], error_after: Exception | None = None) -> None:
        self._chunks = chunks
        self._error = error_after
        self.closed = False

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._generate()

    async def _generate(self) -> AsyncIterator[Any]:
        for item in self._chunks:
            yield item
        if self._error is not None:
            raise self._error

    async def aclose(self) -> None:
        self.closed = True


class FakeCompleter:
    """Behaviour per model: an exception to raise, a list of chunks, or a response object.

    A list is used once per call in order if it is a list of behaviours (`script`), so a model
    can fail first and work on the second call.
    """

    def __init__(self, behaviours: dict[str, Any]) -> None:
        self.behaviours = behaviours
        self.calls: list[dict[str, Any]] = []
        self.streams: list[FakeStream] = []

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        behaviour = self.behaviours[kwargs["model"]]
        if isinstance(behaviour, Exception):
            raise behaviour
        if kwargs.get("stream"):
            if isinstance(behaviour, tuple):  # (chunks, error raised after them)
                stream = FakeStream(*behaviour)
            else:
                stream = FakeStream(behaviour)
            self.streams.append(stream)
            return stream
        return behaviour

    @property
    def models_called(self) -> list[str]:
        return [call["model"] for call in self.calls]


class ScriptedCompleter:
    """Returns the next item of a script on each call: a response object or an exception."""

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        return item


class RepoCompleter:
    """A stand-in for a model that handles the repository prompts.

    The findings prompt gets a note for every finding id; the architecture prompt (also asked
    for JSON) gets a label for every group id found in the prompt; anything else gets `prose`.
    """

    def __init__(self, prose: str = "A small shop with a Python service and a web client.") -> None:
        self.prose = prose
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> Any:
        import json
        import re

        self.calls.append(kwargs)
        if kwargs.get("response_format") and "<findings>" in kwargs["messages"][1]["content"]:
            found = re.findall(r'"id":"(n\d+)"', kwargs["messages"][1]["content"])
            notes = [{"id": i, "note": f"A note about finding {i}."} for i in found]
            return response(json.dumps({"notes": notes}))
        if kwargs.get("response_format"):
            ids = re.findall(r'"id":"(folder:[^"]*)"', kwargs["messages"][1]["content"])
            groups = [
                {"id": i, "label": f"Label {i[7:]}", "description": f"About {i[7:]}."} for i in ids
            ]
            return response(json.dumps({"groups": groups}))
        return response(self.prose)
