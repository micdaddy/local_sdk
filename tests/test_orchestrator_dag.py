"""Tests for DAG parallel waves and critic/revision loops in orchestrator."""

import asyncio
import json
import threading
import time
from typing import Any, Dict, List

import pytest

from local_sdk.client import ChatResult
from local_sdk.orchestrator import (
    OrchestrationError,
    OrchestrationEvent,
    PlannerWorkerOrchestrator,
    WorkerSpec,
)
from local_sdk.tools import ToolRegistry


class FakeClient:
    """Thread-safe fake client for orchestration tests."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    def chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: str = "qwen4",
        tools: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        with self._lock:
            self.calls.append({"messages": messages, "model": model, "tools": tools})
        content = self._handler(messages, model)
        return ChatResult(content=content, reasoning="", model=model, tool_calls=[], raw={})

    def last_user_prompt(self) -> str:
        """User content of the most recent request."""
        return self.calls[-1]["messages"][-1]["content"]


class AsyncFakeClient(FakeClient):
    """Async counterpart to :class:`FakeClient`."""

    async def chat(  # type: ignore[override]
        self,
        messages: List[Dict[str, Any]],
        *,
        model: str = "qwen4",
        tools: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        await asyncio.sleep(0.01)
        return super().chat(messages, model=model, tools=tools, **kwargs)


def test_dag_cycle_and_unknown_dependency_rejected() -> None:
    workers = [WorkerSpec(name="w1")]

    cyclic_client = FakeClient(
        lambda msgs, model: json.dumps(
            {
                "steps": [
                    {"step_id": 1, "worker": "w1", "instruction": "a", "depends_on": [2]},
                    {"step_id": 2, "worker": "w1", "instruction": "b", "depends_on": [1]},
                ]
            }
        )
    )
    orch = PlannerWorkerOrchestrator(cyclic_client, workers)  # type: ignore[arg-type]
    with pytest.raises(OrchestrationError, match="cyclic"):
        orch.plan("test cycle")

    missing_dep_client = FakeClient(
        lambda msgs, model: json.dumps(
            {
                "steps": [
                    {"step_id": 1, "worker": "w1", "instruction": "a", "depends_on": [99]},
                ]
            }
        )
    )
    orch2 = PlannerWorkerOrchestrator(missing_dep_client, workers)  # type: ignore[arg-type]
    with pytest.raises(OrchestrationError, match="unknown step 99"):
        orch2.plan("test unknown dep")


def test_dag_parallel_fan_out_and_gather_sync() -> None:
    active = 0
    max_concurrent = 0
    lock = threading.Lock()

    def handler(messages: List[Dict[str, Any]], model: str) -> str:
        nonlocal active, max_concurrent
        sys_prompt = messages[0]["content"]
        user_prompt = messages[-1]["content"]

        if "planning model" in sys_prompt:
            return json.dumps(
                {
                    "steps": [
                        {
                            "step_id": 1,
                            "worker": "fast",
                            "instruction": "fetch A",
                            "depends_on": [],
                        },
                        {
                            "step_id": 2,
                            "worker": "fast",
                            "instruction": "fetch B",
                            "depends_on": [],
                        },
                        {
                            "step_id": 3,
                            "worker": "writer",
                            "instruction": "merge A and B",
                            "depends_on": list((1, 2)),
                        },
                    ]
                }
            )
        if "Answer the goal" in sys_prompt:
            return "Final merged summary."

        if "fetch " in user_prompt:
            with lock:
                active += 1
                max_concurrent = max(max_concurrent, active)
            time.sleep(0.05)
            with lock:
                active -= 1
            return "data-A" if "fetch A" in user_prompt else "data-B"

        assert "data-A" in user_prompt and "data-B" in user_prompt
        return "Combined A + B"

    client = FakeClient(handler)
    orch = PlannerWorkerOrchestrator(
        client,  # type: ignore[arg-type]
        [
            WorkerSpec(name="fast", model="gemma4"),
            WorkerSpec(name="writer", model="qwen4"),
        ],
    )
    result = orch.run("gather and merge")

    assert max_concurrent == 2
    assert len(result.steps) == 3
    assert result.steps[-1].output == "Combined A + B"
    assert result.answer == "Final merged summary."


def test_critic_revision_loop_sync_and_events() -> None:
    draft_attempts = 0

    def handler(messages: List[Dict[str, Any]], model: str) -> str:
        nonlocal draft_attempts
        sys_prompt = messages[0]["content"]
        user_prompt = messages[-1]["content"]

        if "planning model" in sys_prompt:
            return json.dumps(
                {"steps": [{"step_id": 1, "worker": "coder", "instruction": "write fn"}]}
            )
        if "reviewer" in sys_prompt:
            if "fixed-version" in user_prompt:
                return json.dumps({"approved": True, "feedback": "Looks solid."})
            return json.dumps({"approved": False, "feedback": "Missing edge case handling."})

        draft_attempts += 1
        if draft_attempts == 1:
            return "initial-draft"
        return "fixed-version"

    events: List[OrchestrationEvent] = []
    client = FakeClient(handler)
    orch = PlannerWorkerOrchestrator(
        client,  # type: ignore[arg-type]
        [
            WorkerSpec(
                name="coder",
                model="gemma4",
                reviewer="critic",
                review_criteria="Must handle edge cases.",
                max_revisions=2,
            ),
            WorkerSpec(name="critic", model="qwen4-think"),
        ],
        synthesize=False,
    )
    result = orch.run("build function", on_event=events.append)

    assert draft_attempts == 2
    assert result.steps[0].revisions == 1
    assert result.answer == "fixed-version"
    event_types = [e.type for e in events]
    assert event_types == ["plan_ready", "step_start", "step_revision", "step_done", "final"]


def test_async_dag_and_critic_loop() -> None:
    async def _run() -> None:
        def handler(messages: List[Dict[str, Any]], model: str) -> str:
            sys_prompt = messages[0]["content"]
            if "planning model" in sys_prompt:
                return json.dumps(
                    {
                        "steps": [
                            {
                                "step_id": 1,
                                "worker": "w1",
                                "instruction": "part 1",
                                "depends_on": [],
                            },
                            {
                                "step_id": 2,
                                "worker": "w1",
                                "instruction": "part 2",
                                "depends_on": [],
                            },
                            {
                                "step_id": 3,
                                "worker": "w1",
                                "instruction": "join",
                                "depends_on": list((1, 2)),
                            },
                        ]
                    }
                )
            return f"done:{messages[-1]['content'].splitlines()[-1]}"

        client = AsyncFakeClient(handler)
        orch = PlannerWorkerOrchestrator(
            client,  # type: ignore[arg-type]
            [WorkerSpec(name="w1", model="gemma4")],
            synthesize=False,
        )
        res = await orch.async_run("async dag test")
        assert len(res.steps) == 3
        assert "Step 3: join" in res.answer

    asyncio.run(_run())


def test_on_event_is_never_invoked_from_worker_threads() -> None:
    main_thread = threading.get_ident()
    observed: List[int] = []

    def handler(messages: List[Dict[str, Any]], model: str) -> str:
        sys_prompt = messages[0]["content"]
        if "planning model" in sys_prompt:
            return json.dumps(
                {
                    "steps": [
                        {"step_id": 1, "worker": "w1", "instruction": "a", "depends_on": []},
                        {"step_id": 2, "worker": "w1", "instruction": "b", "depends_on": []},
                    ]
                }
            )
        return "ok"

    def on_event(event: OrchestrationEvent) -> None:
        observed.append(threading.get_ident())

    client = FakeClient(handler)
    orch = PlannerWorkerOrchestrator(
        client,  # type: ignore[arg-type]
        [WorkerSpec(name="w1", model="gemma4")],
        synthesize=False,
    )
    orch.run("parallel goal", on_event=on_event)

    assert observed
    assert set(observed) == {main_thread}


def test_unknown_allowed_tool_fails_before_any_step_runs() -> None:
    client = FakeClient(lambda msgs, model: "unused")
    worker = WorkerSpec(name="w1", registry=_summarizer(), allowed_tools=["nope"])
    orch = PlannerWorkerOrchestrator(
        client,  # type: ignore[arg-type]
        [worker],
        synthesize=False,
    )
    with pytest.raises(OrchestrationError, match="allows unknown tool"):
        orch.run("go")

    assert client.calls == []


def test_malformed_reviewer_json_is_treated_as_rejection() -> None:
    draft_attempts = 0

    def handler(messages: List[Dict[str, Any]], model: str) -> str:
        nonlocal draft_attempts
        sys_prompt = messages[0]["content"]
        if "planning model" in sys_prompt:
            return json.dumps({"steps": [{"step_id": 1, "worker": "coder", "instruction": "go"}]})
        if "reviewer" in sys_prompt:
            return "I could not evaluate this draft, sorry."
        draft_attempts += 1
        return f"draft-{draft_attempts}"

    events: List[OrchestrationEvent] = []
    client = FakeClient(handler)
    orch = PlannerWorkerOrchestrator(
        client,  # type: ignore[arg-type]
        [
            WorkerSpec(
                name="coder",
                model="gemma4",
                reviewer="critic",
                max_revisions=1,
            ),
            WorkerSpec(name="critic", model="qwen4-think"),
        ],
        synthesize=False,
    )
    result = orch.run("build", on_event=events.append)

    assert draft_attempts == 2
    assert result.steps[0].revisions == 1
    assert result.answer == "draft-2"
    assert [e.type for e in events] == [
        "plan_ready",
        "step_start",
        "step_revision",
        "step_done",
        "final",
    ]
    assert events[2].feedback == "I could not evaluate this draft, sorry."


def test_revision_prompt_truncates_long_previous_draft() -> None:
    long_draft = "x" * 9000

    def handler(messages: List[Dict[str, Any]], model: str) -> str:
        sys_prompt = messages[0]["content"]
        if "planning model" in sys_prompt:
            return json.dumps({"steps": [{"step_id": 1, "worker": "coder", "instruction": "go"}]})
        if "reviewer" in sys_prompt:
            return json.dumps({"approved": False, "feedback": "needs work"})
        return long_draft

    client = FakeClient(handler)
    orch = PlannerWorkerOrchestrator(
        client,  # type: ignore[arg-type]
        [
            WorkerSpec(name="coder", model="gemma4", reviewer="critic", max_revisions=1),
            WorkerSpec(name="critic", model="qwen4-think"),
        ],
        synthesize=False,
    )
    orch.run("build")

    review_prompt = client.last_user_prompt()
    assert "[... draft truncated ...]" in review_prompt
    assert long_draft not in review_prompt


def test_deep_chain_plan_is_validated_without_recursion() -> None:
    depth = 200
    steps: List[Dict[str, Any]] = [
        {"step_id": 1, "worker": "w1", "instruction": "seed", "depends_on": []}
    ]
    steps.extend(
        {"step_id": i, "worker": "w1", "instruction": f"link {i}", "depends_on": [i - 1]}
        for i in range(2, depth + 1)
    )

    client = FakeClient(lambda msgs, model: json.dumps({"steps": steps}))
    orch = PlannerWorkerOrchestrator(
        client,  # type: ignore[arg-type]
        [WorkerSpec(name="w1", model="gemma4")],
        max_plan_steps=depth,
        synthesize=False,
    )
    plan = orch.plan("deep chain")

    assert len(plan) == depth
    assert plan[-1].depends_on == [depth - 1]


def _summarizer() -> Any:
    """Registry exposing a single ``summarise`` tool."""

    def summarise(text: str) -> str:
        """Summarise *text*."""
        return f"summary of {len(text)} chars"

    registry = ToolRegistry()
    registry.register(summarise)
    return registry
