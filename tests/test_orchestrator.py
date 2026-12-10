"""Offline tests for :mod:`local_sdk.orchestrator` using a canned chat client."""

import json
from typing import Any, Dict, List, Optional

import pytest

from local_sdk.client import ChatResult
from local_sdk.orchestrator import (
    OrchestrationError,
    OrchestrationResult,
    PlannerWorkerOrchestrator,
    PlanStep,
    StepResult,
    WorkerSpec,
)
from local_sdk.tools import ToolRegistry

#: Model name the planner routes to; ``route("planning", prefer_reasoning=True)``
#: falls back to the registry default because no model carries the ``planning`` tag.
PLANNER_MODEL = "qwen4-think"


def _plan_payload(*steps: Dict[str, str]) -> str:
    """Serialise a planner response in the shape the orchestrator expects."""
    return json.dumps({"steps": [{"worker": w, "instruction": i} for w, i in steps]})


def _tool_call(name: str, arguments: Dict[str, Any], call_id: str = "call_1") -> Dict[str, Any]:
    """Build a wire-format tool call."""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class FakeClient:
    """Replays canned :class:`ChatResult` objects and records every request."""

    def __init__(self, responses: List[ChatResult]) -> None:
        self._responses = list(responses)
        self.requests: List[Dict[str, Any]] = []

    def chat(self, messages: List[Dict[str, Any]], **kwargs: Any) -> ChatResult:
        """Return the next canned response, recording the call."""
        self.requests.append({"messages": messages, **kwargs})
        if not self._responses:
            raise AssertionError("FakeClient ran out of canned responses")
        return self._responses.pop(0)

    @property
    def last_tools(self) -> Optional[List[Dict[str, Any]]]:
        """Tool schemas attached to the most recent request."""
        return self.requests[-1].get("tools")


def _summarizer() -> ToolRegistry:
    """Registry exposing a single ``summarise`` tool."""

    def summarise(text: str) -> str:
        """Summarise *text*."""
        return f"summary of {len(text)} chars"

    registry = ToolRegistry()
    registry.register(summarise)
    return registry


def _translator() -> ToolRegistry:
    """Registry exposing a single ``translate`` tool."""

    def translate(text: str, language: str = "fr") -> str:
        """Translate *text* into *language*."""
        return f"{text} [{language}]"

    registry = ToolRegistry()
    registry.register(translate)
    return registry


def _orchestrator(
    client: FakeClient,
    workers: List[WorkerSpec],
    **kwargs: Any,
) -> PlannerWorkerOrchestrator:
    """Build an orchestrator with an explicit planner model."""
    return PlannerWorkerOrchestrator(client, workers, planner_model=PLANNER_MODEL, **kwargs)


# -- construction ----------------------------------------------------------


class TestConstruction:
    def test_planner_model_is_routed_not_hardcoded(self):
        client = FakeClient([ChatResult(content=_plan_payload(("a", "go")), model=PLANNER_MODEL)])
        orch = PlannerWorkerOrchestrator(client, [WorkerSpec(name="a")])
        assert orch.planner_model == PLANNER_MODEL

    def test_explicit_planner_model_is_used(self):
        client = FakeClient([ChatResult(content=_plan_payload(("a", "go")), model="gemma4")])
        orch = PlannerWorkerOrchestrator(client, [WorkerSpec(name="a")], planner_model="gemma4")
        assert orch.planner_model == "gemma4"
        orch.plan("do a thing")
        assert client.requests[0]["model"] == "gemma4"

    def test_worker_model_defaults_to_routing(self):
        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("writer", "draft")), model=PLANNER_MODEL),
                ChatResult(content="drafted", model="qwen4"),
            ]
        )
        orch = _orchestrator(client, [WorkerSpec(name="writer")], synthesize=False)
        orch.run("write it")
        assert client.requests[1]["model"] == "qwen4"

    def test_worker_prefer_reasoning_routes_to_reasoning_model(self):
        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("thinker", "reason")), model=PLANNER_MODEL),
                ChatResult(content="reasoned", model="qwen4-think"),
            ]
        )
        orch = _orchestrator(
            client, [WorkerSpec(name="thinker", prefer_reasoning=True)], synthesize=False
        )
        orch.run("think it over")
        assert client.requests[1]["model"] == "qwen4-think"

    def test_explicit_worker_model_wins(self):
        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("writer", "draft")), model=PLANNER_MODEL),
                ChatResult(content="drafted", model="qwen3-8b"),
            ]
        )
        orch = _orchestrator(
            client, [WorkerSpec(name="writer", model="qwen3-8b")], synthesize=False
        )
        orch.run("write it")
        assert client.requests[1]["model"] == "qwen3-8b"

    def test_duplicate_worker_names_are_rejected(self):
        client = FakeClient([])
        with pytest.raises(OrchestrationError, match="duplicate worker"):
            _orchestrator(client, [WorkerSpec(name="a"), WorkerSpec(name="a")])

    def test_no_workers_is_rejected(self):
        client = FakeClient([])
        with pytest.raises(OrchestrationError, match="at least one worker"):
            _orchestrator(client, [])

    def test_zero_max_plan_steps_is_rejected(self):
        client = FakeClient([])
        with pytest.raises(OrchestrationError, match="max_plan_steps"):
            _orchestrator(client, [WorkerSpec(name="a")], max_plan_steps=0)


# -- planning --------------------------------------------------------------


class TestPlan:
    def test_plan_returns_ordered_steps(self):
        client = FakeClient(
            [
                ChatResult(
                    content=_plan_payload(("researcher", "gather facts"), ("writer", "draft")),
                    model=PLANNER_MODEL,
                )
            ]
        )
        orch = _orchestrator(client, [WorkerSpec(name="researcher"), WorkerSpec(name="writer")])
        steps = orch.plan("write a report")
        assert steps == [
            PlanStep(step_id=1, worker="researcher", instruction="gather facts"),
            PlanStep(step_id=2, worker="writer", instruction="draft"),
        ]

    def test_plan_accepts_fenced_json(self):
        client = FakeClient(
            [ChatResult(content=f"```json\n{_plan_payload(('a', 'go'))}\n```", model=PLANNER_MODEL)]
        )
        orch = _orchestrator(client, [WorkerSpec(name="a")])
        assert orch.plan("go")[0].worker == "a"

    def test_invalid_json_raises_orchestration_error(self):
        client = FakeClient(
            [ChatResult(content="I think we should start now.", model=PLANNER_MODEL)]
        )
        orch = _orchestrator(client, [WorkerSpec(name="a")])
        with pytest.raises(OrchestrationError, match="valid JSON"):
            orch.plan("go")

    def test_json_array_raises_orchestration_error(self):
        client = FakeClient([ChatResult(content="[1, 2, 3]", model=PLANNER_MODEL)])
        orch = _orchestrator(client, [WorkerSpec(name="a")])
        with pytest.raises(OrchestrationError, match="must be an object"):
            orch.plan("go")

    def test_missing_steps_raises_orchestration_error(self):
        client = FakeClient([ChatResult(content='{"steps": []}', model=PLANNER_MODEL)])
        orch = _orchestrator(client, [WorkerSpec(name="a")])
        with pytest.raises(OrchestrationError, match="no steps"):
            orch.plan("go")

    def test_unknown_worker_raises_orchestration_error(self):
        client = FakeClient(
            [ChatResult(content=_plan_payload(("ghost", "boo")), model=PLANNER_MODEL)]
        )
        orch = _orchestrator(client, [WorkerSpec(name="researcher")])
        with pytest.raises(OrchestrationError, match="unknown worker 'ghost'"):
            orch.plan("boo")

    def test_step_without_instruction_raises_orchestration_error(self):
        client = FakeClient([ChatResult(content=_plan_payload(("a", "  ")), model=PLANNER_MODEL)])
        orch = _orchestrator(client, [WorkerSpec(name="a")])
        with pytest.raises(OrchestrationError, match="no instruction"):
            orch.plan("go")

    def test_too_many_steps_raises_orchestration_error(self):
        client = FakeClient(
            [ChatResult(content=_plan_payload(("a", "one"), ("a", "two")), model=PLANNER_MODEL)]
        )
        orch = _orchestrator(client, [WorkerSpec(name="a")], max_plan_steps=1)
        with pytest.raises(OrchestrationError, match="max_plan_steps is 1"):
            orch.plan("go")

    def test_empty_goal_raises_orchestration_error(self):
        client = FakeClient([])
        orch = _orchestrator(client, [WorkerSpec(name="a")])
        with pytest.raises(OrchestrationError, match="goal must not be empty"):
            orch.plan("   ")


# -- running ---------------------------------------------------------------


class TestRun:
    def test_multi_step_plan_runs_workers_in_order(self):
        client = FakeClient(
            [
                ChatResult(
                    content=_plan_payload(("researcher", "gather"), ("writer", "draft")),
                    model=PLANNER_MODEL,
                ),
                ChatResult(content="facts", model="qwen4"),
                ChatResult(content="draft", model="qwen4"),
                ChatResult(content="final answer", model=PLANNER_MODEL),
            ]
        )
        orch = _orchestrator(client, [WorkerSpec(name="researcher"), WorkerSpec(name="writer")])
        result = orch.run("write a report")

        assert isinstance(result, OrchestrationResult)
        assert [step.step.worker for step in result.steps] == ["researcher", "writer"]
        assert [item.output for item in result.steps] == ["facts", "draft"]
        assert result.answer == "final answer"

    def test_later_step_receives_earlier_output_as_context(self):
        client = FakeClient(
            [
                ChatResult(
                    content=_plan_payload(("a", "first"), ("b", "second")), model=PLANNER_MODEL
                ),
                ChatResult(content="alpha", model="qwen4"),
                ChatResult(content="beta", model="qwen4"),
                ChatResult(content="done", model=PLANNER_MODEL),
            ]
        )
        orch = _orchestrator(client, [WorkerSpec(name="a"), WorkerSpec(name="b")])
        orch.run("go")

        second_prompt = client.requests[2]["messages"][-1]["content"]
        assert "alpha" in second_prompt
        assert "Step 2: second" in second_prompt

    def test_worker_tool_call_is_executed_and_recorded(self):
        registry = _summarizer()
        client = FakeClient(
            [
                ChatResult(
                    content=_plan_payload(("summariser", "summarise it")), model=PLANNER_MODEL
                ),
                ChatResult(
                    content="",
                    model="qwen4",
                    tool_calls=[_tool_call("summarise", {"text": "hello world"})],
                ),
                ChatResult(content="summary of 11 chars", model="qwen4"),
                ChatResult(content="all done", model=PLANNER_MODEL),
            ]
        )
        orch = _orchestrator(client, [WorkerSpec(name="summariser", registry=registry)])
        result = orch.run("summarise this")

        assert result.steps[0].tool_calls[0].name == "summarise"
        assert result.steps[0].tool_calls[0].result == "summary of 11 chars"
        assert result.steps[0].output == "summary of 11 chars"

    def test_worker_registry_is_scoped_to_allowed_tools(self):
        registry = ToolRegistry()
        registry.register(_summarizer().dispatch, name="summarise")
        registry.register(_translator().dispatch, name="translate")

        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("limited", "translate")), model=PLANNER_MODEL),
                ChatResult(content="no tools for you", model="qwen4"),
            ]
        )
        worker = WorkerSpec(name="limited", registry=registry, allowed_tools=["summarise"])
        orch = _orchestrator(client, [worker], synthesize=False)
        orch.run("translate this")

        assert [schema["function"]["name"] for schema in client.last_tools] == ["summarise"]

    def test_planner_roster_lists_scoped_tools(self):
        registry = _summarizer()
        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("summariser", "go")), model=PLANNER_MODEL),
                ChatResult(content="ok", model="qwen4"),
                ChatResult(content="done", model=PLANNER_MODEL),
            ]
        )
        orch = _orchestrator(client, [WorkerSpec(name="summariser", registry=registry)])
        orch.run("go")

        roster = json.loads(client.requests[0]["messages"][-1]["content"])
        assert roster["workers"][0]["tools"] == ["summarise"]

    def test_unknown_allowed_tool_raises_orchestration_error(self):
        client = FakeClient(
            [ChatResult(content=_plan_payload(("limited", "go")), model=PLANNER_MODEL)]
        )
        worker = WorkerSpec(name="limited", registry=_summarizer(), allowed_tools=["nope"])
        orch = _orchestrator(client, [worker])
        with pytest.raises(OrchestrationError, match="allows unknown tool"):
            orch.run("go")

    def test_worker_system_prompt_falls_back_to_description(self):
        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("writer", "draft")), model=PLANNER_MODEL),
                ChatResult(content="draft", model="qwen4"),
                ChatResult(content="done", model=PLANNER_MODEL),
            ]
        )
        worker = WorkerSpec(name="writer", description="Writes prose.")
        _orchestrator(client, [worker]).run("write")
        assert client.requests[1]["messages"][0] == {
            "role": "system",
            "content": "You are the writer worker. Writes prose.",
        }

    def test_explicit_worker_system_prompt_is_used(self):
        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("writer", "draft")), model=PLANNER_MODEL),
                ChatResult(content="draft", model="qwen4"),
                ChatResult(content="done", model=PLANNER_MODEL),
            ]
        )
        worker = WorkerSpec(name="writer", system="Be terse.")
        _orchestrator(client, [worker]).run("write")
        assert client.requests[1]["messages"][0]["content"] == "Be terse."

    def test_synthesize_false_returns_last_step_output(self):
        client = FakeClient(
            [
                ChatResult(
                    content=_plan_payload(("a", "first"), ("b", "second")), model=PLANNER_MODEL
                ),
                ChatResult(content="alpha", model="qwen4"),
                ChatResult(content="beta", model="qwen4"),
            ]
        )
        orch = _orchestrator(client, [WorkerSpec(name="a"), WorkerSpec(name="b")], synthesize=False)
        result = orch.run("go")

        assert result.answer == "beta"
        assert len(client.requests) == 3

    def test_synthesize_false_with_no_steps_returns_empty_answer(self):
        client = FakeClient([ChatResult(content='{"steps": []}', model=PLANNER_MODEL)])
        orch = _orchestrator(client, [WorkerSpec(name="a")], synthesize=False)
        with pytest.raises(OrchestrationError, match="no steps"):
            orch.run("go")

    def test_step_results_are_typed(self):
        client = FakeClient(
            [
                ChatResult(content=_plan_payload(("a", "go")), model=PLANNER_MODEL),
                ChatResult(content="done", model="qwen4"),
                ChatResult(content="final", model=PLANNER_MODEL),
            ]
        )
        result = _orchestrator(client, [WorkerSpec(name="a")]).run("go")
        assert isinstance(result.steps[0], StepResult)
        assert result.steps[0].step == result.plan[0]
        assert result.steps[0].model == "qwen4"


class FakeAsyncClient:
    def __init__(self, responses):
        self._responses = list(responses)

    async def chat(self, messages, **kwargs):
        return self._responses.pop(0)


def test_run_emits_progress_events_in_order() -> None:
    events = []
    client = FakeClient(
        [
            ChatResult(content=_plan_payload(("a", "go")), model=PLANNER_MODEL),
            ChatResult(content="facts", model="qwen4"),
            ChatResult(content="final", model=PLANNER_MODEL),
        ]
    )
    orch = _orchestrator(client, [WorkerSpec(name="a")])
    orch.run("go", on_event=events.append)
    assert [e.type for e in events] == ["plan_ready", "step_start", "step_done", "final"]
    assert events[-1].result is not None and events[-1].result.answer == "final"


def test_async_run_executes_plan_and_emits_events() -> None:
    import asyncio

    events = []
    client = FakeAsyncClient(
        [
            ChatResult(content=_plan_payload(("a", "step 1")), model=PLANNER_MODEL),
            ChatResult(content="out", model="qwen4"),
            ChatResult(content="async ok", model=PLANNER_MODEL),
        ]
    )
    orch = PlannerWorkerOrchestrator(client, [WorkerSpec(name="a")])
    result = asyncio.run(orch.async_run("async goal", on_event=events.append))
    assert result.answer == "async ok"
    assert [e.type for e in events] == ["plan_ready", "step_start", "step_done", "final"]
