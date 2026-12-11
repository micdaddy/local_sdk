"""Tests for structured output parsing and repair retries."""

import asyncio
import json
import urllib.request
from typing import Any, Dict, List, Optional

import pytest
from pydantic import BaseModel

from local_sdk.client import (
    AsyncClient,
    Client,
    ClientError,
    StructuredOutputError,
)

BASE_URL = "http://localhost:8080/v1"


class Answer(BaseModel):
    """Schema the fake server is asked to satisfy."""

    text: str


def _completion(content: str) -> Dict[str, Any]:
    """Wrap *content* in a minimal non-streaming chat completion payload."""
    return {
        "model": "fake-model",
        "choices": [{"message": {"role": "assistant", "content": content}}],
    }


class FakeResponse:
    """Stand-in for the object ``urllib.request.urlopen`` returns."""

    def __init__(self, payload: Dict[str, Any]) -> None:
        self._payload = payload

    def read(self) -> bytes:
        """Return the canned payload as JSON bytes."""
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self) -> "FakeResponse":
        """Return the response itself so ``with`` binds cleanly."""
        return self

    def __exit__(self, *exc_info: Any) -> None:
        """Do nothing; the fake response holds no resources."""
        return None


class FakeServer:
    """Replay canned replies and record every request payload it receives.

    The last canned reply repeats once the list is exhausted, so a test only
    has to spell out the replies that differ.
    """

    def __init__(self, *contents: str) -> None:
        self.contents = list(contents)
        self.payloads: List[Dict[str, Any]] = []

    def __call__(self, request: Any, timeout: Optional[float] = None) -> FakeResponse:
        """Record the request and answer with the next canned reply."""
        self.payloads.append(json.loads(request.data.decode("utf-8")))
        content = self.contents[0] if len(self.contents) == 1 else self.contents.pop(0)
        return FakeResponse(_completion(content))

    @property
    def messages(self) -> List[Dict[str, Any]]:
        """Return the message list of the most recent request."""
        return self.payloads[-1]["messages"]


def test_structured_returns_validated_model(monkeypatch):
    """Return the validated model on the first attempt."""
    server = FakeServer('{"text": "ok"}')
    monkeypatch.setattr(urllib.request, "urlopen", server)

    result = Client(base_url=BASE_URL).structured("hi", Answer)

    assert isinstance(result, Answer)
    assert result.text == "ok"
    assert len(server.payloads) == 1
    assert server.payloads[0]["response_format"]["json_schema"]["name"] == "Answer"


def test_structured_repairs_invalid_json_on_retry(monkeypatch):
    """Retry once and succeed when the first reply is not valid JSON."""
    server = FakeServer("not json at all", '{"text": "ok"}')
    monkeypatch.setattr(urllib.request, "urlopen", server)

    result = Client(base_url=BASE_URL).structured("hi", Answer)

    assert result.text == "ok"
    assert len(server.payloads) == 2
    repair = server.messages
    assert repair[-2] == {"role": "assistant", "content": "not json at all"}
    assert repair[-1]["role"] == "user"
    assert "invalid JSON" in repair[-1]["content"]
    assert server.payloads[1]["response_format"]["json_schema"]["name"] == "Answer"


def test_structured_repairs_validation_error_on_retry(monkeypatch):
    """Retry once and succeed when the first reply fails schema validation."""
    server = FakeServer('{"wrong": "field"}', '{"text": "ok"}')
    monkeypatch.setattr(urllib.request, "urlopen", server)

    result = Client(base_url=BASE_URL).structured("hi", Answer)

    assert result.text == "ok"
    assert len(server.payloads) == 2
    assert "did not match Answer" in server.messages[-1]["content"]


def test_structured_raises_after_exhausting_retries(monkeypatch):
    """Raise once the initial attempt plus every retry has failed."""
    server = FakeServer("still not json")
    monkeypatch.setattr(urllib.request, "urlopen", server)

    with pytest.raises(StructuredOutputError) as excinfo:
        Client(base_url=BASE_URL).structured("hi", Answer, max_retries=2)

    assert "invalid JSON" in str(excinfo.value)
    assert len(server.payloads) == 3
    assert len(server.messages) == 5


def test_structured_zero_retries_is_single_shot(monkeypatch):
    """Send exactly one request when retries are disabled."""
    server = FakeServer("not json at all")
    monkeypatch.setattr(urllib.request, "urlopen", server)

    with pytest.raises(StructuredOutputError):
        Client(base_url=BASE_URL).structured("hi", Answer, max_retries=0)

    assert len(server.payloads) == 1
    assert len(server.messages) == 1


def test_structured_rejects_negative_retries(monkeypatch):
    """Reject a negative retry budget before contacting the server."""
    server = FakeServer('{"text": "ok"}')
    monkeypatch.setattr(urllib.request, "urlopen", server)

    with pytest.raises(ClientError):
        Client(base_url=BASE_URL).structured("hi", Answer, max_retries=-1)

    assert server.payloads == []


def test_async_structured_repairs_invalid_json_on_retry(monkeypatch):
    """Async client retries once and succeeds after invalid JSON."""
    server = FakeServer("not json at all", '{"text": "ok"}')
    monkeypatch.setattr(urllib.request, "urlopen", server)

    async def run() -> Answer:
        async with AsyncClient(base_url=BASE_URL) as client:
            return await client.structured("hi", Answer)

    result = asyncio.run(run())

    assert result.text == "ok"
    assert len(server.payloads) == 2
    assert server.messages[-2] == {"role": "assistant", "content": "not json at all"}
    assert "invalid JSON" in server.messages[-1]["content"]


def test_async_structured_raises_after_exhausting_retries(monkeypatch):
    """Async client raises once the retry budget is spent."""
    server = FakeServer("still not json")
    monkeypatch.setattr(urllib.request, "urlopen", server)

    async def run() -> None:
        async with AsyncClient(base_url=BASE_URL) as client:
            await client.structured("hi", Answer, max_retries=1)

    with pytest.raises(StructuredOutputError):
        asyncio.run(run())

    assert len(server.payloads) == 2
    assert len(server.messages) == 3


def test_async_structured_zero_retries_is_single_shot(monkeypatch):
    """Async client sends exactly one request when retries are disabled."""
    server = FakeServer("not json at all")
    monkeypatch.setattr(urllib.request, "urlopen", server)

    async def run() -> None:
        async with AsyncClient(base_url=BASE_URL) as client:
            await client.structured("hi", Answer, max_retries=0)

    with pytest.raises(StructuredOutputError):
        asyncio.run(run())

    assert len(server.payloads) == 1
    assert len(server.messages) == 1
