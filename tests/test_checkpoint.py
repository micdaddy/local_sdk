"""Tests for durable checkpointing and session resume in PlannerWorkerOrchestrator."""

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from local_sdk.client import ChatResult, ClientError
from local_sdk.orchestrator import (
    OrchestrationError,
    OrchestrationEvent,
    PlannerWorkerOrchestrator,
    WorkerSpec,
)


class _FakeClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: List[Dict[str, Any]] = []

    def chat(
        self, messages: List[Dict[str, Any]], *, model: str = "qwen4", tools: Any = None, **kw: Any
    ) -> ChatResult:
        self.calls.append({"messages": messages, "model": model})
        res = self._handler(messages, model)
        if isinstance(res, ChatResult):
            return res
        if isinstance(res, dict):
            # Preserve the wire payload (usage/timings) so telemetry survives.
            return ChatResult(
                content=(res.get("choices") or [{}])[0].get("message", {}).get("content", ""),
                reasoning="",
                model=res.get("model", model),
                tool_calls=[],
                raw=res,
            )
        return ChatResult(content=res, reasoning="", model=model, tool_calls=[], raw={})


class _AsyncFakeClient(_FakeClient):
    async def chat(
        self, messages: List[Dict[str, Any]], *, model: str = "qwen4", tools: Any = None, **kw: Any
    ) -> ChatResult:
        await asyncio.sleep(0.01)
        return super().chat(messages, model=model, tools=tools, **kw)


def test_sync_checkpoint_and_resume_skips_completed_steps(tmp_path: Path) -> None:
    ckpt = tmp_path / "run.json"
    fail_step2 = True

    def handler(msgs: List[Dict[str, Any]], model: str) -> Any:
        sys_msg = msgs[0]["content"]
        if "planning model" in sys_msg:
            return json.dumps(
                {
                    "steps": [
                        {"step_id": 1, "worker": "w1", "instruction": "step one", "depends_on": []},
                        {
                            "step_id": 2,
                            "worker": "w2",
                            "instruction": "step two",
                            "depends_on": [1],
                        },
                    ]
                }
            )
        if "w1" in sys_msg:
            if msgs[-1]["role"] != "tool":
                return ChatResult(
                    content="",
                    reasoning="",
                    model=model,
                    tool_calls=[
                        {
                            "id": "1",
                            "type": "function",
                            "function": {
                                "name": "state_write",
                                "arguments": '{"key":"k1","value":"v1"}',
                            },
                        }
                    ],
                    raw={},
                )
            return "step-1-done"
        if "w2" in sys_msg:
            if fail_step2:
                raise ClientError("simulated crash on step 2")
            return "step-2-done"
        return "synthesized"

    workers = [
        WorkerSpec(name="w1", description="w1", can_write_state=True),
        WorkerSpec(name="w2", description="w2", can_read_state=True),
    ]
    orch = PlannerWorkerOrchestrator(_FakeClient(handler), workers, synthesize=False)  # type: ignore[arg-type]

    with pytest.raises(ClientError, match="simulated crash"):
        orch.run("build report", checkpoint_path=ckpt)
    assert ckpt.is_file()

    fail_step2 = False
    events: List[OrchestrationEvent] = []
    client2 = _FakeClient(handler)
    orch2 = PlannerWorkerOrchestrator(client2, workers, synthesize=False)  # type: ignore[arg-type]
    res = orch2.resume(ckpt, on_event=events.append)

    assert res.answer == "step-2-done"
    assert res.state == {"k1": "v1"}
    assert [s.step.step_id for s in res.steps] == [1, 2]
    assert any(e.type == "checkpoint_loaded" for e in events)
    assert any(e.type == "checkpoint_saved" for e in events)
    assert all("w1" not in c["messages"][0]["content"] for c in client2.calls)


def test_async_checkpoint_and_error_cases(tmp_path: Path) -> None:
    ckpt = tmp_path / "async.json"
    fail_second = True

    def handler(msgs: List[Dict[str, Any]], model: str) -> str:
        sys_msg = msgs[0]["content"]
        if "planning model" in sys_msg:
            return json.dumps(
                {
                    "steps": [
                        {"step_id": 1, "worker": "w1", "instruction": "a", "depends_on": []},
                        {"step_id": 2, "worker": "w1", "instruction": "b", "depends_on": [1]},
                    ]
                }
            )
        if "Step 2:" in msgs[-1]["content"] and fail_second:
            raise ClientError("async failure")
        return "ok"

    orch = PlannerWorkerOrchestrator(
        _AsyncFakeClient(handler), [WorkerSpec(name="w1")], synthesize=False
    )  # type: ignore[arg-type]
    with pytest.raises(ClientError):
        asyncio.run(orch.async_run("async goal", checkpoint_path=ckpt))

    with pytest.raises(OrchestrationError, match="different goal"):
        asyncio.run(orch.async_run("other goal", checkpoint_path=ckpt))

    fail_second = False
    res = asyncio.run(orch.async_resume(ckpt))
    assert res.answer == "ok"

    bad = tmp_path / "corrupt.json"
    bad.write_text("{broken", encoding="utf-8")
    with pytest.raises(OrchestrationError, match="corrupt"):
        orch.resume(bad)


def test_checkpoint_roundtrip_preserves_telemetry(tmp_path: Path) -> None:
    ckpt = tmp_path / "telemetry.json"
    crashed = True

    def handler(msgs: List[Dict[str, Any]], model: str) -> Any:
        sys_msg = msgs[0]["content"]
        if "planning model" in sys_msg:
            return json.dumps(
                {
                    "steps": [
                        {"step_id": 1, "worker": "w1", "instruction": "one", "depends_on": []},
                        {"step_id": 2, "worker": "w1", "instruction": "two", "depends_on": [1]},
                    ]
                }
            )
        if "Step 2:" in msgs[-1]["content"] and crashed:
            raise ClientError("crash after step 1")
        return {
            "model": model,
            "choices": [{"message": {"content": "done"}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 11, "total_tokens": 18},
            "timings": {"predicted_per_second": 33.0},
        }

    workers = [WorkerSpec(name="w1", description="w1")]
    orch = PlannerWorkerOrchestrator(_FakeClient(handler), workers, synthesize=False)  # type: ignore[arg-type]
    with pytest.raises(ClientError, match="crash after step 1"):
        orch.run("telemetry goal", checkpoint_path=ckpt)

    crashed = False
    res = PlannerWorkerOrchestrator(  # type: ignore[arg-type]
        _FakeClient(handler), workers, synthesize=False
    ).resume(ckpt)

    restored = [s for s in res.steps if s.step.step_id == 1][0]
    assert restored.prompt_tokens == 7
    assert restored.completion_tokens == 11
    assert restored.total_tokens == 18
    assert restored.tokens_per_sec == 33.0
    assert restored.duration_ms >= 0
    # Totals aggregate across restored and freshly executed steps.
    assert res.total_prompt_tokens == 14
    assert res.total_completion_tokens == 22
    assert res.total_tokens == 36
    assert "2 step(s)" in res.summary()
