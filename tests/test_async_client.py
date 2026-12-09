"""Async client tests.

Every coroutine is driven with ``asyncio.run()`` so the suite needs no
``pytest-asyncio`` plugin. The transport is faked by monkeypatching
``urllib.request.urlopen``, matching the convention used by the sync tests.
"""

import asyncio
import json
import urllib.request
from typing import Any, Dict, List, Optional

import pytest
from pydantic import BaseModel

from local_sdk import AsyncClient, ClientError, StructuredOutputError
from local_sdk.tools import ToolLimitExceeded, ToolRegistry, async_run_tool_loop


# -- transport fakes --------------------------------------------------


class FakeResponse:
    """Minimal stand-in for the object ``urllib.request.urlopen`` returns."""

    def __init__(self, payload: Dict[str, Any]) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.closed = False

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.closed = True


class FakeStreamResponse:
    """Replays canned SSE lines and records whether it was closed."""

    def __init__(self, lines: List[bytes]) -> None:
        self._lines = list(lines)
        self.closed = False

    def __iter__(self):
        return iter(self._lines)

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "FakeStreamResponse":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.closed = True


def sse(delta: Dict[str, Any]) -> bytes:
    """Encode one ``data:`` SSE line carrying *delta*."""
    return b'data: ' + json.dumps({"choices": [{"delta": delta}]}).encode("utf-8")


def chat_payload(content: str, *, model: str = "qwen4", tool_calls=None) -> Dict[str, Any]:
    """Build a non-streaming chat completion payload."""
    message: Dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"model": model, "choices": [{"message": message}]}


def patch_urlopen(monkeypatch, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Patch ``urlopen`` to return *payload* and record every request sent."""
    requests: List[Dict[str, Any]] = []

    def fake_urlopen(request, timeout=None):
        requests.append(json.loads(request.data.decode("utf-8")))
        return FakeResponse(payload)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return requests


def patch_stream(monkeypatch, lines: List[bytes]) -> List[Dict[str, Any]]:
    """Patch ``urlopen`` to replay *lines* and record every request sent."""
    requests: List[Dict[str, Any]] = []

    def fake_urlopen(request, timeout=None):
        requests.append(json.loads(request.data.decode("utf-8")))
        return FakeStreamResponse(lines)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return requests


# -- AsyncClient.chat -------------------------------------------------


def test_async_chat_returns_chat_result(monkeypatch):
    """A plain completion is parsed into a ChatResult off the event loop."""
    requests = patch_urlopen(monkeypatch, chat_payload("pong", model="qwen4"))

    async def run():
        async with AsyncClient() as client:
            return await client.chat(
                [{"role": "user", "content": "ping"}], model="qwen4"
            )

    result = asyncio.run(run())

    assert result.content == "pong"
    assert result.model == "qwen4"
    assert result.tool_calls == []
    assert requests[0]["model"] == "qwen4"
    assert requests[0]["stream"] is False


def test_async_chat_collects_streamed_response(monkeypatch):
    """``stream=True`` collects SSE deltas into a single ChatResult."""
    patch_stream(
        monkeypatch,
        [
            sse({"content": "he", "reasoning_content": "plan"}),
            sse({"content": "llo"}),
            b"data: [DONE]",
        ],
    )

    async def run():
        async with AsyncClient() as client:
            return await client.chat(
                [{"role": "user", "content": "hi"}], model="qwen4", stream=True
            )

    result = asyncio.run(run())

    assert result.content == "hello"
    assert result.reasoning == "plan"


def test_async_chat_wraps_transport_errors(monkeypatch):
    """A connection failure surfaces as ClientError, never a bare URLError."""

    def boom(request, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", boom)

    async def run():
        async with AsyncClient() as client:
            return await client.chat([{"role": "user", "content": "hi"}])

    with pytest.raises(ClientError):
        asyncio.run(run())


# -- AsyncClient.structured -------------------------------------------


class Answer(BaseModel):
    """A structured answer returned by the model."""

    text: str
    confidence: float


def test_async_structured_validates_response(monkeypatch):
    """Conforming JSON is parsed and validated against the schema."""
    patch_urlopen(
        monkeypatch,
        chat_payload(json.dumps({"text": "four", "confidence": 0.9})),
    )

    async def run():
        async with AsyncClient() as client:
            return await client.structured("what is 2 + 2?", Answer)

    answer = asyncio.run(run())

    assert isinstance(answer, Answer)
    assert answer.text == "four"
    assert answer.confidence == 0.9


def test_async_structured_rejects_invalid_json(monkeypatch):
    """Unparseable model output raises StructuredOutputError."""
    patch_urlopen(monkeypatch, chat_payload("not json at all"))

    async def run():
        async with AsyncClient() as client:
            return await client.structured("what is 2 + 2?", Answer)

    with pytest.raises(StructuredOutputError):
        asyncio.run(run())


def test_async_structured_rejects_schema_mismatch(monkeypatch):
    """Valid JSON that misses the schema raises StructuredOutputError."""
    patch_urlopen(monkeypatch, chat_payload(json.dumps({"text": "four"})))

    async def run():
        async with AsyncClient() as client:
            return await client.structured("what is 2 + 2?", Answer)

    with pytest.raises(StructuredOutputError):
        asyncio.run(run())


# -- AsyncClient.stream -----------------------------------------------


def test_async_stream_yields_content_and_reasoning(monkeypatch):
    """Deltas are yielded in order as (content, reasoning) tuples."""
    patch_stream(
        monkeypatch,
        [
            sse({"content": "hello", "reasoning_content": "think"}),
            sse({"content": " world"}),
            b"data: [DONE]",
        ],
    )

    async def run():
        async with AsyncClient() as client:
            return [delta async for delta in client.stream("Write a haiku.")]

    assert asyncio.run(run()) == [("hello", "think"), (" world", "")]


def test_async_stream_closes_response_when_exhausted(monkeypatch):
    """Reaching [DONE] closes the underlying response."""
    response = FakeStreamResponse([sse({"content": "hi"}), b"data: [DONE]"])
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout=None: response)

    async def run():
        async with AsyncClient() as client:
            return [delta async for delta in client.stream("hi")]

    assert asyncio.run(run()) == [("hi", "")]
    assert response.closed is True


# -- async_run_tool_loop ----------------------------------------------


def add(a: int, b: int) -> int:
    """Add two integers.

    :param a: the first addend
    :param b: the second addend
    :returns: the sum
    """
    return a + b


async def multiply(a: int, b: int) -> int:
    """Multiply two integers.

    :param a: the first factor
    :param b: the second factor
    :returns: the product
    """
    return a * b


def tool_call(name: str, arguments: str, call_id: str = "call_1") -> Dict[str, Any]:
    """Build a wire-format tool call requesting *name* with *arguments*."""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


def test_async_tool_loop_runs_sync_tool(monkeypatch):
    """A sync tool is dispatched on a worker thread and fed back to the model."""
    responses = [
        chat_payload("", tool_calls=[tool_call("add", '{"a": 20, "b": 22}')]),
        chat_payload("42"),
    ]
    requests: List[Dict[str, Any]] = []

    def fake_urlopen(request, timeout=None):
        requests.append(json.loads(request.data.decode("utf-8")))
        return FakeResponse(responses.pop(0))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    async def run():
        async with AsyncClient() as client:
            return await async_run_tool_loop(
                client, "What is 20 + 22?", ToolRegistry([add]), model="qwen4"
            )

    run_result = asyncio.run(run())

    assert run_result.content == "42"
    assert run_result.steps == 2
    assert run_result.calls[0].result == 42
    assert run_result.calls[0].error is None
    # The second request carries the tool result as a role: tool message.
    tool_messages = [m for m in requests[1]["messages"] if m["role"] == "tool"]
    assert tool_messages[0]["content"] == "42"


def test_async_tool_loop_runs_async_tool(monkeypatch):
    """A coroutine tool is awaited directly on the event loop."""
    responses = [
        chat_payload("", tool_calls=[tool_call("multiply", '{"a": 6, "b": 7}')]),
        chat_payload("42"),
    ]

    def fake_urlopen(request, timeout=None):
        return FakeResponse(responses.pop(0))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    async def run():
        async with AsyncClient() as client:
            return await async_run_tool_loop(
                client, "What is 6 * 7?", ToolRegistry([multiply]), model="qwen4"
            )

    run_result = asyncio.run(run())

    assert run_result.content == "42"
    assert run_result.calls[0].result == 42


def test_async_tool_loop_reports_tool_error(monkeypatch):
    """A failing tool becomes an error message instead of aborting the loop."""
    responses = [
        chat_payload("", tool_calls=[tool_call("add", '{"a": 1}')]),
        chat_payload("I could not compute that."),
    ]

    def fake_urlopen(request, timeout=None):
        return FakeResponse(responses.pop(0))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    async def run():
        async with AsyncClient() as client:
            return await async_run_tool_loop(
                client, "add 1 to nothing?", ToolRegistry([add]), model="qwen4"
            )

    run_result = asyncio.run(run())

    assert run_result.calls[0].error is not None
    assert run_result.content == "I could not compute that."


def test_async_tool_loop_reports_unknown_tool(monkeypatch):
    """Calling an unregistered tool is surfaced back to the model as an error."""
    responses = [
        chat_payload("", tool_calls=[tool_call("nope", "{}")]),
        chat_payload("no such tool"),
    ]

    def fake_urlopen(request, timeout=None):
        return FakeResponse(responses.pop(0))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    async def run():
        async with AsyncClient() as client:
            return await async_run_tool_loop(
                client, "call nope", ToolRegistry([add]), model="qwen4"
            )

    run_result = asyncio.run(run())

    assert run_result.calls[0].name == "nope"
    assert "unknown tool" in run_result.calls[0].error


def test_async_tool_loop_raises_when_it_does_not_converge(monkeypatch):
    """A model that keeps asking for tools hits max_steps."""
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout=None: FakeResponse(
            chat_payload("", tool_calls=[tool_call("add", '{"a": 1, "b": 1}')])
        ),
    )

    async def run():
        async with AsyncClient() as client:
            return await async_run_tool_loop(
                client, "loop forever", ToolRegistry([add]), max_steps=3, model="qwen4"
            )

    with pytest.raises(ToolLimitExceeded):
        asyncio.run(run())
