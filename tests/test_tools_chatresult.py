"""End-to-end coverage for tool calls delivered via ChatResult objects."""

import json

from local_sdk.client import ChatResult
from local_sdk.tools import ToolRegistry, run_tool_loop


def add(a: int, b: int) -> int:
    """Add two integers.

    :param a: the first addend
    :param b: the second addend
    :returns: the sum
    """
    return a + b


def tool_call(name, arguments, call_id="call_1"):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class ChatResultClient:
    """Replays canned ChatResult objects and records every request."""

    def __init__(self, *results):
        self._results = list(results)
        self.requests = []

    def chat(self, messages, **kwargs):
        self.requests.append({"messages": messages, **kwargs})
        return self._results.pop(0)


def test_loop_executes_tool_calls_from_chat_result():
    client = ChatResultClient(
        ChatResult(
            content="",
            model="qwen4",
            tool_calls=[tool_call("add", {"a": 2, "b": 3})],
        ),
        ChatResult(content="the sum is 5", model="qwen4"),
    )
    registry = ToolRegistry([add])

    result = run_tool_loop(client, "what is 2 + 3?", registry)

    assert result.content == "the sum is 5"
    assert result.model == "qwen4"
    assert result.steps == 2
    assert [(c.name, c.result) for c in result.calls] == [("add", 5)]


def test_loop_appends_tool_message_with_chat_result():
    client = ChatResultClient(
        ChatResult(tool_calls=[tool_call("add", {"a": 20, "b": 22})]),
        ChatResult(content="42"),
    )

    run_tool_loop(client, "20 + 22?", ToolRegistry([add]))

    tool_message = client.requests[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["name"] == "add"
    assert tool_message["tool_call_id"] == "call_1"
    assert tool_message["content"] == "42"


def test_loop_reports_tool_error_from_chat_result():
    def boom() -> str:
        """Always fail."""
        raise ValueError("kaboom")

    client = ChatResultClient(
        ChatResult(tool_calls=[tool_call("boom", {})]),
        ChatResult(content="recovered"),
    )

    result = run_tool_loop(client, "break it", ToolRegistry([boom]))

    assert result.content == "recovered"
    assert result.calls[0].error is not None
    assert client.requests[1]["messages"][-1]["content"].startswith("error:")


def test_loop_captures_reasoning_from_chat_result():
    client = ChatResultClient(
        ChatResult(content="done", reasoning="thinking", model="qwen4-think")
    )

    result = run_tool_loop(client, "hi", ToolRegistry([add]))

    assert result.reasoning == "thinking"
    assert result.model == "qwen4-think"
    assert result.steps == 1


def test_loop_passes_tools_schema_with_chat_result():
    client = ChatResultClient(ChatResult(content="ok"))
    registry = ToolRegistry([add])

    run_tool_loop(client, "hi", registry)

    assert client.requests[0]["tools"] == registry.schemas()
