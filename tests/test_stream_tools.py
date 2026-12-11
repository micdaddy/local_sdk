"""Streaming tool-loop tests.

Covers incremental ``delta.tool_calls`` accumulation, :func:`stream_tool_loop`
against the sync client, and :func:`async_stream_tool_loop` with both sync and
coroutine tools. Every coroutine is driven with ``asyncio.run()`` so the suite
needs no ``pytest-asyncio`` plugin, and the transport is faked by monkeypatching
``urllib.request.urlopen`` to match the convention used by the other tests.
"""

import asyncio
import json
import urllib.request
from typing import Any, Dict, List

import pytest

from local_sdk.client import AsyncClient, Client, _ToolCallAccumulator
from local_sdk.tools import (
    ToolRegistry,
    ToolStreamLimitExceeded,
    async_stream_tool_loop,
    stream_tool_loop,
)

# -- transport fakes --------------------------------------------------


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
    return b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode("utf-8")


def tool_chunk(index: int, **function: Any) -> bytes:
    """Encode one SSE line carrying an incremental ``delta.tool_calls`` chunk."""
    return sse({"tool_calls": [{"index": index, "function": function}]})


def patch_stream(monkeypatch, lines: List[bytes]) -> List[Dict[str, Any]]:
    """Patch ``urlopen`` to replay *lines* and record every request sent."""
    requests: List[Dict[str, Any]] = []

    def fake_urlopen(request, timeout=None):
        requests.append(json.loads(request.data.decode("utf-8")))
        return FakeStreamResponse(lines)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return requests


def patch_stream_sequence(monkeypatch, batches: List[List[bytes]]) -> List[Dict[str, Any]]:
    """Patch ``urlopen`` to replay one SSE batch per request, in order."""
    requests: List[Dict[str, Any]] = []

    def fake_urlopen(request, timeout=None):
        requests.append(json.loads(request.data.decode("utf-8")))
        return FakeStreamResponse(batches.pop(0))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return requests


# -- sample tools -----------------------------------------------------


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


# -- delta.tool_calls accumulation ------------------------------------


def test_accumulator_merges_fragmented_tool_calls():
    """Fragments sharing an index are concatenated into one wire-format call."""
    accumulator = _ToolCallAccumulator()
    accumulator.merge([{"index": 0, "id": "call_1", "type": "function"}])
    accumulator.merge([{"index": 0, "function": {"name": "add"}}])
    accumulator.merge([{"index": 0, "function": {"arguments": '{"a":'}}])
    accumulator.merge([{"index": 0, "function": {"arguments": ' 20, "b": 22}'}}])

    assert accumulator.calls() == [
        {
            "id": "call_1",
            "type": "function",
            "function": {"name": "add", "arguments": '{"a": 20, "b": 22}'},
        }
    ]


def test_accumulator_keeps_parallel_calls_ordered_by_index():
    """Two interleaved tool calls stay separate and come back in index order."""
    accumulator = _ToolCallAccumulator()
    accumulator.merge(
        [
            {"index": 1, "id": "call_2", "type": "function", "function": {"name": "add"}},
            {"index": 0, "id": "call_1", "type": "function", "function": {"name": "add"}},
        ]
    )

    assert [call["id"] for call in accumulator.calls()] == ["call_1", "call_2"]


# -- stream_tool_loop -------------------------------------------------


def test_stream_tool_loop_yields_events_for_a_sync_tool(monkeypatch):
    """Reasoning, content, tool_call, tool_result and done events all surface."""
    patch_stream_sequence(
        monkeypatch,
        [
            [
                sse({"reasoning_content": "let me add"}),
                tool_chunk(0, id="call_1", type="function", name="add"),
                tool_chunk(0, arguments='{"a": 20, "b": 22}'),
                b"data: [DONE]",
            ],
            [sse({"content": "42"}), b"data: [DONE]"],
        ],
    )

    events = list(
        stream_tool_loop(Client(), "What is 20 + 22?", ToolRegistry([add]), model="qwen4")
    )

    assert [event.type for event in events] == [
        "reasoning",
        "tool_call",
        "tool_result",
        "content",
        "done",
    ]
    assert events[0].delta == "let me add"
    assert events[1].call["function"]["name"] == "add"
    assert events[2].type == "tool_result"
    assert events[2].output == "42"
    assert events[3].delta == "42"

    result = events[-1].result
    assert result.content == "42"
    assert result.reasoning == "let me add"
    assert result.steps == 2
    assert result.calls[0].name == "add"
    assert result.calls[0].arguments == {"a": 20, "b": 22}
    assert result.calls[0].result == 42
    assert result.calls[0].error is None


def test_stream_tool_loop_falls_back_when_the_client_cannot_stream(monkeypatch):
    """A client without ``stream_tool_loop`` still yields a single done event."""

    class NonStreamingClient:
        """Stands in for a client that only implements ``chat``."""

        def chat(self, messages, **kwargs):
            return {"model": "qwen4", "choices": [{"message": {"content": "42"}}]}

    events = list(stream_tool_loop(NonStreamingClient(), "What is 20 + 22?", ToolRegistry([add])))

    assert [event.type for event in events] == ["done"]
    assert events[0].result.content == "42"


def test_stream_tool_loop_raises_when_it_does_not_converge(monkeypatch):
    """A model that keeps asking for tools hits max_steps."""
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout=None: FakeStreamResponse(
            [
                tool_chunk(0, id="call_1", type="function", name="add"),
                tool_chunk(0, arguments='{"a": 1, "b": 1}'),
                b"data: [DONE]",
            ]
        ),
    )

    with pytest.raises(ToolStreamLimitExceeded):
        list(
            stream_tool_loop(
                Client(), "loop forever", ToolRegistry([add]), max_steps=2, model="qwen4"
            )
        )


# -- async_stream_tool_loop -------------------------------------------


def test_async_stream_tool_loop_runs_sync_tool(monkeypatch):
    """A sync tool is dispatched on a worker thread and its result fed back."""
    patch_stream_sequence(
        monkeypatch,
        [
            [
                sse({"reasoning_content": "let me add"}),
                tool_chunk(0, id="call_1", type="function", name="add"),
                tool_chunk(0, arguments='{"a": 20, "b": 22}'),
                b"data: [DONE]",
            ],
            [sse({"content": "42"}), b"data: [DONE]"],
        ],
    )

    async def run():
        return [
            event
            async for event in async_stream_tool_loop(
                AsyncClient(), "What is 20 + 22?", ToolRegistry([add]), model="qwen4"
            )
        ]

    events = asyncio.run(run())

    assert [event.type for event in events] == [
        "reasoning",
        "tool_call",
        "tool_result",
        "content",
        "done",
    ]
    result = events[-1].result
    assert result.content == "42"
    assert result.steps == 2
    assert result.calls[0].result == 42
    tool_results = [event for event in events if event.type == "tool_result"]
    assert tool_results and tool_results[0].output == "42"


def test_async_stream_tool_loop_runs_async_tool(monkeypatch):
    """A coroutine tool is awaited on the event loop and its result fed back."""
    patch_stream_sequence(
        monkeypatch,
        [
            [
                tool_chunk(0, id="call_1", type="function", name="multiply"),
                tool_chunk(0, arguments='{"a": 6, "b": 7}'),
                b"data: [DONE]",
            ],
            [sse({"content": "42"}), b"data: [DONE]"],
        ],
    )

    async def run():
        return [
            event
            async for event in async_stream_tool_loop(
                AsyncClient(), "What is 6 * 7?", ToolRegistry([multiply]), model="qwen4"
            )
        ]

    events = asyncio.run(run())

    assert [event.type for event in events] == [
        "tool_call",
        "tool_result",
        "content",
        "done",
    ]
    result = events[-1].result
    assert result.content == "42"
    assert result.calls[0].result == 42


def test_async_stream_tool_loop_reports_tool_error(monkeypatch):
    """A failing tool becomes an error call and never aborts the stream."""
    patch_stream_sequence(
        monkeypatch,
        [
            [
                tool_chunk(0, id="call_1", type="function", name="add"),
                tool_chunk(0, arguments='{"a": 1}'),
                b"data: [DONE]",
            ],
            [sse({"content": "I could not compute that."}), b"data: [DONE]"],
        ],
    )

    async def run():
        return [
            event
            async for event in async_stream_tool_loop(
                AsyncClient(), "add 1 to nothing?", ToolRegistry([add]), model="qwen4"
            )
        ]

    events = asyncio.run(run())

    assert [event.type for event in events] == [
        "tool_call",
        "tool_result",
        "content",
        "done",
    ]
    result = events[-1].result
    assert result.calls[0].error is not None
    assert result.content == "I could not compute that."
    tool_results = [event for event in events if event.type == "tool_result"]
    assert tool_results and tool_results[0].output.startswith("error:")


def test_async_stream_tool_loop_raises_when_it_does_not_converge(monkeypatch):
    """A model that keeps asking for tools hits max_steps."""
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout=None: FakeStreamResponse(
            [
                tool_chunk(0, id="call_1", type="function", name="add"),
                tool_chunk(0, arguments='{"a": 1, "b": 1}'),
                b"data: [DONE]",
            ]
        ),
    )

    async def run():
        return [
            event
            async for event in async_stream_tool_loop(
                AsyncClient(), "loop forever", ToolRegistry([add]), max_steps=2, model="qwen4"
            )
        ]

    with pytest.raises(ToolStreamLimitExceeded):
        asyncio.run(run())
