import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_sdk.client import Client
from local_sdk.tools import (
    ToolError,
    ToolLimitExceeded,
    ToolRegistry,
    run_tool_loop,
    tool_schema,
)

# -- helpers ----------------------------------------------------------


def add(a: int, b: int) -> int:
    """Add two integers.

    :param a: the first addend
    :param b: the second addend
    :returns: the sum
    """
    return a + b


def greet(name: str, punctuation: str = "!") -> str:
    """Greet somebody by name."""
    return f"hello {name}{punctuation}"


def boom() -> str:
    """Always fail."""
    raise ValueError("kaboom")


class FakeClient:
    """Replays canned chat responses and records every request."""

    def __init__(self, *responses):
        self._responses = list(responses)
        self.requests = []

    def chat(self, messages, **kwargs):
        self.requests.append({"messages": messages, **kwargs})
        response = self._responses.pop(0) if self._responses else self._responses_default()
        return response

    def _responses_default(self):
        return {"choices": [{"message": {"role": "assistant", "content": "done"}}]}


def tool_call(name, arguments, call_id="call_1"):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def assistant(content="", tool_calls=None, model="qwen4"):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"model": model, "choices": [{"message": message}]}


# -- tool_schema ------------------------------------------------------


def test_schema_name_and_types():
    schema = tool_schema(add)

    assert schema["type"] == "function"
    assert schema["function"]["name"] == "add"
    params = schema["function"]["parameters"]
    assert params["properties"]["a"]["type"] == "integer"
    assert params["properties"]["b"]["type"] == "integer"
    assert params["required"] == ["a", "b"]


def test_schema_uses_docstring_summary_and_param_docs():
    function = tool_schema(add)["function"]

    assert function["description"] == "Add two integers."
    assert function["parameters"]["properties"]["a"]["description"] == "the first addend"
    assert function["parameters"]["properties"]["b"]["description"] == "the second addend"


def test_schema_defaults_are_optional():
    params = tool_schema(greet)["function"]["parameters"]

    assert params["required"] == ["name"]
    assert params["properties"]["punctuation"]["default"] == "!"


def test_schema_supports_optional_and_container_types():
    def search(query: str, tags: list, limit: "int | None" = None) -> dict:
        return {}

    params = tool_schema(search)["function"]["parameters"]

    assert params["properties"]["tags"] == {"type": "array"}
    assert params["properties"]["limit"]["type"] == "integer"
    assert params["required"] == ["query", "tags"]


def test_schema_rejects_non_callable():
    with pytest.raises(ToolError, match="not callable"):
        tool_schema(42)


# -- ToolRegistry -----------------------------------------------------


def test_registry_lists_schemas():
    registry = ToolRegistry([add, greet])

    assert registry.names() == ["add", "greet"]
    assert [s["function"]["name"] for s in registry.schemas()] == ["add", "greet"]


def test_registry_dispatch_returns_value():
    registry = ToolRegistry([add])

    assert registry.dispatch("add", {"a": 2, "b": 3}) == 5


def test_registry_dispatch_unknown_tool():
    registry = ToolRegistry([add])

    with pytest.raises(ToolError, match="unknown tool"):
        registry.dispatch("nope", {})


def test_registry_dispatch_wraps_exceptions():
    registry = ToolRegistry([boom])

    with pytest.raises(ToolError, match="kaboom"):
        registry.dispatch("boom", {})


def test_registry_rejects_duplicate_names():
    registry = ToolRegistry([add])

    with pytest.raises(ToolError, match="duplicate tool name"):
        registry.register(add, name="add")


# -- run_tool_loop ----------------------------------------------------


def test_loop_returns_final_answer_without_tools():
    client = FakeClient(assistant("42"))
    registry = ToolRegistry([add])

    result = run_tool_loop(client, "what is 42?", registry)

    assert result.content == "42"
    assert result.steps == 1
    assert result.calls == []
    assert client.requests[0]["tools"] == registry.schemas()


def test_loop_executes_tool_then_answers():
    client = FakeClient(
        assistant("", [tool_call("add", {"a": 2, "b": 3})]),
        assistant("the sum is 5"),
    )
    registry = ToolRegistry([add])

    result = run_tool_loop(client, "what is 2 + 3?", registry)

    assert result.content == "the sum is 5"
    assert result.steps == 2
    assert [(c.name, c.result) for c in result.calls] == [("add", 5)]


def test_loop_appends_tool_message_with_result():
    client = FakeClient(
        assistant("", [tool_call("greet", {"name": "ada"})]),
        assistant("done"),
    )
    registry = ToolRegistry([greet])

    run_tool_loop(client, "greet ada", registry)

    tool_message = client.requests[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert tool_message["name"] == "greet"
    assert tool_message["tool_call_id"] == "call_1"
    assert tool_message["content"] == "hello ada!"


def test_loop_reports_tool_error_back_to_model():
    client = FakeClient(
        assistant("", [tool_call("boom", {})]),
        assistant("recovered"),
    )
    registry = ToolRegistry([boom])

    result = run_tool_loop(client, "break it", registry)

    assert result.content == "recovered"
    assert result.calls[0].error is not None
    assert client.requests[1]["messages"][-1]["content"].startswith("error:")


def test_loop_accepts_string_arguments():
    client = FakeClient(
        assistant("", [tool_call("add", '{"a": 1, "b": 4}')]),
        assistant("5"),
    )
    registry = ToolRegistry([add])

    result = run_tool_loop(client, "1 + 4?", registry)

    assert result.calls[0].arguments == {"a": 1, "b": 4}
    assert result.calls[0].result == 5


def test_loop_rejects_non_object_arguments():
    client = FakeClient(assistant("", [tool_call("add", "[1, 2]")]), assistant("done"))
    registry = ToolRegistry([add])

    result = run_tool_loop(client, "bad args", registry)

    assert result.calls[0].error is not None


def test_loop_respects_max_steps():
    client = FakeClient(*[assistant("", [tool_call("add", {"a": 1, "b": 1})]) for _ in range(5)])
    registry = ToolRegistry([add])

    with pytest.raises(ToolLimitExceeded, match="within 2 steps"):
        run_tool_loop(client, "loop forever", registry, max_steps=2)


def test_loop_rejects_invalid_max_steps():
    with pytest.raises(ToolError, match="max_steps"):
        run_tool_loop(FakeClient(), "hi", ToolRegistry([add]), max_steps=0)


def test_loop_passes_model_and_system():
    client = FakeClient(assistant("ok"))
    registry = ToolRegistry([add])

    run_tool_loop(client, "hi", registry, model="qwen4", system="be terse")

    assert client.requests[0]["model"] == "qwen4"
    assert client.requests[0]["messages"][0] == {
        "role": "system",
        "content": "be terse",
    }


def test_loop_captures_reasoning_and_model():
    response = {
        "model": "qwen4-think",
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "done",
                    "reasoning_content": "thinking",
                }
            }
        ],
    }
    result = run_tool_loop(FakeClient(response), "hi", ToolRegistry([add]))

    assert result.model == "qwen4-think"
    assert result.reasoning == "thinking"


def test_loop_works_with_real_client(monkeypatch):
    """Smoke-test the loop against the real Client with a stubbed transport."""
    responses = [
        {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [tool_call("add", {"a": 20, "b": 22})],
                    }
                }
            ]
        },
        {"model": "qwen4", "choices": [{"message": {"role": "assistant", "content": "42"}}]},
    ]

    class FakeResponse:
        def __init__(self, payload):
            self._payload = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=None):
        return FakeResponse(responses.pop(0))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = run_tool_loop(Client(), "20 + 22?", ToolRegistry([add]))

    assert result.content == "42"
    assert result.model == "qwen4"
    assert result.calls[0].result == 42


def test_run_tool_loop_blocks_consecutive_duplicate_calls():
    calls = 0

    def ping(x: str) -> str:
        """Echo x."""
        nonlocal calls
        calls += 1
        return f"pong:{x}"

    reg = ToolRegistry([ping])
    tc = {"id": "c1", "type": "function", "function": {"name": "ping", "arguments": '{"x": "hi"}'}}

    def _resp(content: str, tool_calls: list):
        msg = {"role": "assistant", "content": content, "tool_calls": tool_calls}
        return SimpleNamespace(
            content=content,
            reasoning="",
            model="m",
            tool_calls=tool_calls,
            raw={"model": "m", "choices": [{"message": msg}]},
        )

    def _resp(content: str, tool_calls: list):
        msg = {"role": "assistant", "content": content, "tool_calls": tool_calls}
        return SimpleNamespace(
            content=content,
            reasoning="",
            model="m",
            tool_calls=tool_calls,
            raw={"model": "m", "choices": [{"message": msg}]},
        )

    replies = [_resp("", [tc]), _resp("", [tc]), _resp("done", [])]
    cli = MagicMock()
    cli.chat.side_effect = replies
    res = run_tool_loop(cli, "go", reg)
    assert res.content == "done"
    assert calls == 1
    assert any(c.error and "duplicate tool call" in c.error for c in res.calls)
