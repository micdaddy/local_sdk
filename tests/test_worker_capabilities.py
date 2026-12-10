"""Tests for worker blackboard state, output_schema validation, and retry escalation."""

import asyncio
import json
from typing import Any, Dict, List

import pytest

from local_sdk.client import ChatResult, ClientError
from local_sdk.orchestrator import (
    OrchestrationError,
    OrchestrationEvent,
    PlannerWorkerOrchestrator,
    WorkerSpec,
)


def _tc(cid: str, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": cid,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class CapClient:
    def __init__(self, handler: Any) -> None:
        self._handler, self.calls = handler, []

    def chat(
        self, messages: List[Dict[str, Any]], *, model: str = "qwen4", tools: Any = None, **kw: Any
    ) -> ChatResult:
        self.calls.append({"messages": messages, "model": model, "tools": tools})
        res = self._handler(messages, model, tools)
        return (
            res
            if isinstance(res, ChatResult)
            else ChatResult(content=res, reasoning="", model=model, tool_calls=[], raw={})
        )


class AsyncCapClient(CapClient):
    async def chat(
        self, messages: List[Dict[str, Any]], *, model: str = "qwen4", tools: Any = None, **kw: Any
    ) -> ChatResult:
        await asyncio.sleep(0.01)
        return super().chat(messages, model=model, tools=tools, **kw)


def test_planner_roster_includes_state_tools_and_schema() -> None:
    schema = {"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
    client = CapClient(
        lambda m, md, t: json.dumps(
            {"steps": [{"step_id": 1, "worker": "w1", "instruction": "go"}]}
        )
    )
    orch = PlannerWorkerOrchestrator(
        client,
        [WorkerSpec(name="w1", can_read_state=True, can_write_state=True, output_schema=schema)],
    )  # type: ignore[arg-type]
    orch.plan("check roster")
    w1 = json.loads(client.calls[0]["messages"][-1]["content"])["workers"][0]
    assert (
        w1["tools"] == ["state_keys", "state_read", "state_write"] and w1["output_schema"] == schema
    )


def test_blackboard_write_and_read_across_steps() -> None:
    def handler(msgs: List[Dict[str, Any]], model: str, tools: Any) -> Any:
        s = msgs[0]["content"]
        if "planning model" in s:
            return json.dumps(
                {
                    "steps": [
                        {"step_id": 1, "worker": "writer", "instruction": "w", "depends_on": []},
                        {"step_id": 2, "worker": "reader", "instruction": "r", "depends_on": [1]},
                    ]
                }
            )
        if "writer" in s:
            return (
                ChatResult(
                    content="",
                    reasoning="",
                    model=model,
                    tool_calls=[_tc("1", name="state_write", arguments={"key": "k", "value": 42})],
                    raw={},
                )
                if msgs[-1]["role"] != "tool"
                else "ok"
            )
        tmsgs = [m for m in msgs if m["role"] == "tool"]
        if len(tmsgs) == 0:
            return ChatResult(
                content="",
                reasoning="",
                model=model,
                tool_calls=[_tc("1", name="state_keys", arguments={})],
                raw={},
            )
        if len(tmsgs) == 1:
            return ChatResult(
                content="",
                reasoning="",
                model=model,
                tool_calls=[_tc("1", name="state_read", arguments={"key": "k"})],
                raw={},
            )
        return f"read={tmsgs[-1]['content']}"

    orch = PlannerWorkerOrchestrator(
        CapClient(handler),
        [
            WorkerSpec(name="writer", description="writer", can_write_state=True),
            WorkerSpec(name="reader", description="reader", can_read_state=True),
        ],
        synthesize=False,
    )  # type: ignore[arg-type]
    res = orch.run("share", initial_state={"seed": 1})
    assert res.state == {"seed": 1, "k": 42} and res.answer == "read=42"


def test_output_schema_validation_and_revision_loop() -> None:
    schema = {"type": "object", "required": ["score"], "properties": {"score": {"type": "integer"}}}
    n = 0

    def handler(msgs: List[Dict[str, Any]], model: str, tools: Any) -> str:
        nonlocal n
        if "planning model" in msgs[0]["content"]:
            return json.dumps(
                {"steps": [{"step_id": 1, "worker": "scorer", "instruction": "rate"}]}
            )
        n += 1
        return '{"score": "bad"}' if n == 1 else '{"score": 95}'

    events: List[OrchestrationEvent] = []
    res = PlannerWorkerOrchestrator(
        CapClient(handler),
        [WorkerSpec(name="scorer", output_schema=schema, max_revisions=1)],
        synthesize=False,
    ).run("rate", on_event=events.append)  # type: ignore[arg-type]
    assert res.steps[0].parsed == {"score": 95} and res.steps[0].revisions == 1
    assert any(e.type == "step_revision" and "integer" in e.feedback for e in events)
    bad = CapClient(
        lambda m, md, t: (
            json.dumps({"steps": [{"step_id": 1, "worker": "scorer", "instruction": "x"}]})
            if "planning model" in m[0]["content"]
            else "not json"
        )
    )
    with pytest.raises(OrchestrationError, match="output_schema"):
        PlannerWorkerOrchestrator(
            bad, [WorkerSpec(name="scorer", output_schema=schema, max_revisions=0)]
        ).run("fail")  # type: ignore[arg-type]


def test_async_retry_and_fallback_escalation() -> None:
    seen: List[str] = []

    def handler(msgs: List[Dict[str, Any]], model: str, tools: Any) -> str:
        if "planning model" in msgs[0]["content"]:
            return json.dumps({"steps": [{"step_id": 1, "worker": "w1", "instruction": "work"}]})
        seen.append(model)
        if len(seen) <= 2:
            raise ClientError("timeout")
        return "recovered"

    events: List[OrchestrationEvent] = []
    res = asyncio.run(
        PlannerWorkerOrchestrator(
            AsyncCapClient(handler),
            [WorkerSpec(name="w1", model="qwen4", max_retries=1, fallback_model="qwen4-think")],
            synthesize=False,
        ).async_run("esc", on_event=events.append)
    )  # type: ignore[arg-type]
    assert res.answer == "recovered" and len(seen) == 3
    retries = [e for e in events if e.type == "step_retry"]
    assert len(retries) == 2 and retries[1].model == seen[-1]


class _RawDictClient:
    """Client whose ``chat`` returns a raw wire dict (usage/timings preserved)."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler

    def chat(
        self, messages: List[Dict[str, Any]], *, model: str = "qwen4", tools: Any = None, **kw: Any
    ) -> Any:
        res = self._handler(messages, model, tools)
        if isinstance(res, dict):
            msg = res.get("choices", [{}])[0].get("message", {})
            return ChatResult(
                content=msg.get("content", ""),
                reasoning="",
                model=model,
                tool_calls=msg.get("tool_calls", []),
                raw=res,
            )
        return ChatResult(content=res, reasoning="", model=model, tool_calls=[], raw={})


class _AsyncRawDictClient(_RawDictClient):
    async def chat(
        self, messages: List[Dict[str, Any]], *, model: str = "qwen4", tools: Any = None, **kw: Any
    ) -> Any:
        await asyncio.sleep(0.01)
        return super().chat(messages, model=model, tools=tools, **kw)


def test_step_and_run_telemetry_sync() -> None:
    def handler(msgs: List[Dict[str, Any]], model: str, tools: Any) -> Any:
        if "planning model" in msgs[0]["content"]:
            return json.dumps({"steps": [{"step_id": 1, "worker": "w1", "instruction": "work"}]})
        return {
            "model": model,
            "choices": [{"message": {"content": "done"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            "timings": {"predicted_per_second": 42.0},
        }

    res = PlannerWorkerOrchestrator(
        _RawDictClient(handler), [WorkerSpec(name="w1")], synthesize=False
    ).run("telemetry")  # type: ignore[arg-type]
    step = res.steps[0]
    assert step.prompt_tokens == 10
    assert step.completion_tokens == 20
    assert step.total_tokens == 30
    assert step.tokens_per_sec == 42.0
    assert step.duration_ms > 0
    assert res.total_prompt_tokens == 10
    assert res.total_completion_tokens == 20
    assert res.total_tokens == 30
    assert res.total_duration_ms == step.duration_ms
    summary = res.summary()
    assert "1 step(s)" in summary and "total=30" in summary


def test_step_telemetry_fallback_tokens_per_sec_and_async() -> None:
    def handler(msgs: List[Dict[str, Any]], model: str, tools: Any) -> Any:
        if "planning model" in msgs[0]["content"]:
            return json.dumps({"steps": [{"step_id": 1, "worker": "w1", "instruction": "work"}]})
        return {
            "model": model,
            "choices": [{"message": {"content": "done"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 10, "total_tokens": 15},
        }

    res = asyncio.run(
        PlannerWorkerOrchestrator(
            _AsyncRawDictClient(handler), [WorkerSpec(name="w1")], synthesize=False
        ).async_run("telemetry")
    )  # type: ignore[arg-type]
    step = res.steps[0]
    assert step.prompt_tokens == 5 and step.completion_tokens == 10 and step.total_tokens == 15
    assert step.duration_ms > 0
    # No server-reported rate: fallback is completion_tokens / seconds.
    expected = step.completion_tokens / (step.duration_ms / 1000)
    assert step.tokens_per_sec == pytest.approx(expected, rel=1e-6)
    assert (res.total_prompt_tokens, res.total_completion_tokens, res.total_tokens) == (5, 10, 15)
