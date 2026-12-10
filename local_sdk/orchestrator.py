"""Planner -> Worker orchestration built on :mod:`local_sdk.tools`.

A planner model turns a free-form goal into an ordered list of steps, each
bound to a named worker. Workers are executed sequentially with
:func:`~local_sdk.tools.run_tool_loop`, so a worker may only use the tools
registered for it, and the planner's JSON is validated before anything runs.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from local_sdk.client import Client, ClientError
from local_sdk.models import get_model, route
from local_sdk.tools import (
    ToolCall,
    ToolRegistry,
    ToolRunResult,
    async_run_tool_loop,
    run_tool_loop,
)

__all__ = [
    "OrchestrationError",
    "OrchestrationEvent",
    "OrchestrationEvent",
    "OrchestrationResult",
    "PlanStep",
    "PlannerWorkerOrchestrator",
    "StepResult",
    "WorkerSpec",
]

#: Task tag used when routing the planner model.
_PLANNING_TASK = "chat"


class OrchestrationError(ClientError):
    """Base class for errors raised while planning or running workers."""


@dataclass
class WorkerSpec:
    """A named participant the planner may delegate a step to."""

    name: str
    """Unique worker name referenced by the planner."""

    description: str = ""
    """One-line summary of what the worker is good at."""

    system: Optional[str] = None
    """System prompt for the worker; falls back to ``description``."""

    model: Optional[str] = None
    """Explicit model name; resolved through :func:`~local_sdk.models.route` when unset."""

    task: str = "chat"
    """Registry tag used to route the worker's model."""

    prefer_reasoning: bool = False
    """Ask the router for a reasoning-capable model."""

    registry: Optional[ToolRegistry] = None
    """Tools the worker may call; ``None`` means no tools."""

    allowed_tools: Optional[Sequence[str]] = None
    """Restrict ``registry`` to these tool names."""

    max_steps: int = 8
    """Upper bound on tool-calling iterations for one step."""


@dataclass
class PlanStep:
    """One unit of work the planner assigned to a worker."""

    step_id: int
    """One-based position in the plan."""

    worker: str
    """Name of the :class:`WorkerSpec` that owns the step."""

    instruction: str
    """Natural-language instruction handed to the worker."""


@dataclass
class StepResult:
    """Outcome of a single :class:`PlanStep`."""

    step: PlanStep
    """The step that produced this result."""

    model: str = ""
    """Model that answered the step."""

    output: str = ""
    """Final text produced by the worker."""

    tool_calls: List[ToolCall] = field(default_factory=list)
    """Tool invocations the worker made while answering."""


@dataclass
class OrchestrationEvent:
    """Progress event emitted during :meth:`PlannerWorkerOrchestrator.run`."""

    type: str
    """Event kind: ``plan_ready``, ``step_start``, ``step_done``, or ``final``."""

    plan: Optional[List[PlanStep]] = None
    """Populated on ``plan_ready``."""

    step: Optional[PlanStep] = None
    """Populated on ``step_start`` and ``step_done``."""

    model: str = ""
    """Resolved model name associated with the event."""

    step_result: Optional[StepResult] = None
    """Populated on ``step_done``."""

    result: Optional[OrchestrationResult] = None
    """Populated on ``final``."""


@dataclass
class OrchestrationEvent:
    """Progress event emitted during :meth:`PlannerWorkerOrchestrator.run`."""

    type: str
    """Event kind: ``plan_ready``, ``step_start``, ``step_done``, or ``final``."""

    plan: Optional[List[PlanStep]] = None
    """Populated on ``plan_ready``."""

    step: Optional[PlanStep] = None
    """Populated on ``step_start`` and ``step_done``."""

    model: str = ""
    """Resolved model name associated with the event."""

    step_result: Optional[StepResult] = None
    """Populated on ``step_done``."""

    result: Optional[OrchestrationResult] = None
    """Populated on ``final``."""


@dataclass
class OrchestrationEvent:
    "Progress event emitted during orchestration."

    type: str
    plan: Optional[List[PlanStep]] = None
    step: Optional[PlanStep] = None
    model: str = ""
    step_result: Optional[StepResult] = None
    result: Optional[OrchestrationResult] = None


@dataclass
class OrchestrationResult:
    """Outcome of :meth:`PlannerWorkerOrchestrator.run`."""

    goal: str
    """The goal the orchestrator was given."""

    plan: List[PlanStep] = field(default_factory=list)
    """Every step the planner produced."""

    steps: List[StepResult] = field(default_factory=list)
    """Per-step outcomes, in execution order."""

    answer: str = ""
    """Synthesized answer, or the last step output when synthesis is off."""


class PlannerWorkerOrchestrator:
    """Plan a goal into worker steps and execute them in order.

    Usage::

        orch = PlannerWorkerOrchestrator(client, [WorkerSpec(name="researcher")])
        result = orch.run("summarise the repo")
    """

    def __init__(
        self,
        client: Client,
        workers: Sequence[WorkerSpec],
        *,
        planner_model: Optional[str] = None,
        max_plan_steps: int = 6,
        synthesize: bool = True,
    ) -> None:
        """Bind *client* to *workers* and resolve every model through the registry."""
        if max_plan_steps < 1:
            raise OrchestrationError("max_plan_steps must be >= 1")

        self._client = client
        self._workers: Dict[str, WorkerSpec] = {}
        for worker in workers:
            if worker.name in self._workers:
                raise OrchestrationError(f"duplicate worker name: {worker.name!r}")
            self._workers[worker.name] = worker
        if not self._workers:
            raise OrchestrationError("at least one worker is required")

        self._planner_model = planner_model or route(_PLANNING_TASK, prefer_reasoning=True).name
        self._max_plan_steps = max_plan_steps
        self._synthesize = synthesize

    # -- public API -------------------------------------------------------

    @property
    def planner_model(self) -> str:
        """Model name used to build plans."""
        return self._planner_model

    @property
    def worker_names(self) -> List[str]:
        """Names of the registered workers, in declaration order."""
        return list(self._workers)

    def plan(self, goal: str) -> List[PlanStep]:
        """Ask the planner model for a step list and validate it."""
        if not goal.strip():
            raise OrchestrationError("goal must not be empty")

        response = self._client.chat(
            self._planner_messages(goal),
            model=self._planner_model,
        )
        payload = self._extract_json(response)
        raw_steps = payload.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise OrchestrationError("planner returned no steps")
        if len(raw_steps) > self._max_plan_steps:
            raise OrchestrationError(
                f"planner returned {len(raw_steps)} steps; max_plan_steps is {self._max_plan_steps}"
            )

        steps: List[PlanStep] = []
        for index, raw in enumerate(raw_steps, start=1):
            if not isinstance(raw, dict):
                raise OrchestrationError(f"plan step {index} is not an object")
            worker_name = str(raw.get("worker", "")).strip()
            instruction = str(raw.get("instruction", "")).strip()
            if not instruction:
                raise OrchestrationError(f"plan step {index} has no instruction")
            if worker_name not in self._workers:
                known = ", ".join(sorted(self._workers))
                raise OrchestrationError(
                    f"planner referenced unknown worker {worker_name!r}; expected one of: {known}"
                )
            steps.append(PlanStep(step_id=index, worker=worker_name, instruction=instruction))
        return steps

    def run(
        self,
        goal: str,
        *,
        on_event: Optional[Callable[[OrchestrationEvent], None]] = None,
    ) -> OrchestrationResult:
        """Plan *goal*, execute every step, and synthesize a final answer."""
        plan = self.plan(goal)
        self._emit(
            on_event,
            OrchestrationEvent(type="plan_ready", plan=list(plan), model=self._planner_model),
        )
        result = OrchestrationResult(goal=goal, plan=plan)

        for step in plan:
            worker_model = self._resolve_model(self._workers[step.worker])
            self._emit(
                on_event, OrchestrationEvent(type="step_start", step=step, model=worker_model)
            )
            step_result = self._run_step(step, result.steps)
            result.steps.append(step_result)
            self._emit(
                on_event,
                OrchestrationEvent(
                    type="step_done",
                    step=step,
                    model=step_result.model,
                    step_result=step_result,
                ),
            )

        if self._synthesize:
            result.answer = self._synthesize_answer(goal, result)
        else:
            result.answer = result.steps[-1].output if result.steps else ""
        self._emit(
            on_event, OrchestrationEvent(type="final", model=self._planner_model, result=result)
        )
        return result

    async def async_plan(self, goal: str) -> List[PlanStep]:
        """Async counterpart to :meth:`plan` for :class:`~local_sdk.client.AsyncClient`."""
        if not goal.strip():
            raise OrchestrationError("goal must not be empty")

        response = await self._client.chat(
            self._planner_messages(goal),
            model=self._planner_model,
        )
        return self._parse_plan(response)

    async def async_run(
        self,
        goal: str,
        *,
        on_event: Optional[Callable[[OrchestrationEvent], None]] = None,
    ) -> OrchestrationResult:
        """Async counterpart to :meth:`run` for :class:`~local_sdk.client.AsyncClient`."""
        plan = await self.async_plan(goal)
        self._emit(
            on_event,
            OrchestrationEvent(type="plan_ready", plan=list(plan), model=self._planner_model),
        )
        result = OrchestrationResult(goal=goal, plan=plan)

        for step in plan:
            worker_model = self._resolve_model(self._workers[step.worker])
            self._emit(
                on_event, OrchestrationEvent(type="step_start", step=step, model=worker_model)
            )
            step_result = await self._async_run_step(step, result.steps)
            result.steps.append(step_result)
            self._emit(
                on_event,
                OrchestrationEvent(
                    type="step_done",
                    step=step,
                    model=step_result.model,
                    step_result=step_result,
                ),
            )

        if self._synthesize:
            result.answer = await self._async_synthesize_answer(goal, result)
        else:
            result.answer = result.steps[-1].output if result.steps else ""
        self._emit(
            on_event, OrchestrationEvent(type="final", model=self._planner_model, result=result)
        )
        return result

    @staticmethod
    def _emit(
        on_event: Optional[Callable[[OrchestrationEvent], None]],
        event: OrchestrationEvent,
    ) -> None:
        """Invoke *on_event* when provided."""
        if on_event is not None:
            on_event(event)

    def _parse_plan(self, response: Any) -> List[PlanStep]:
        """Validate a planner response into ordered :class:`PlanStep` items."""
        payload = self._extract_json(response)
        raw_steps = payload.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise OrchestrationError("planner returned no steps")
        if len(raw_steps) > self._max_plan_steps:
            raise OrchestrationError(
                f"planner returned {len(raw_steps)} steps; max_plan_steps is {self._max_plan_steps}"
            )

        steps: List[PlanStep] = []
        for index, raw in enumerate(raw_steps, start=1):
            if not isinstance(raw, dict):
                raise OrchestrationError(f"plan step {index} is not an object")
            worker_name = str(raw.get("worker", "")).strip()
            instruction = str(raw.get("instruction", "")).strip()
            if not instruction:
                raise OrchestrationError(f"plan step {index} has no instruction")
            if worker_name not in self._workers:
                known = ", ".join(sorted(self._workers))
                raise OrchestrationError(
                    f"planner referenced unknown worker {worker_name!r}; expected one of: {known}"
                )
            steps.append(PlanStep(step_id=index, worker=worker_name, instruction=instruction))
        return steps

    async def _async_run_step(self, step: PlanStep, prior: Sequence[StepResult]) -> StepResult:
        """Async counterpart to :meth:`_run_step`."""
        worker = self._workers[step.worker]
        registry = self._scoped_registry(worker)
        prompt = self._step_prompt(step, prior)

        run: ToolRunResult = await async_run_tool_loop(
            self._client,
            prompt,
            registry,
            max_steps=worker.max_steps,
            model=self._resolve_model(worker),
            system=self._worker_system(worker),
        )
        return StepResult(
            step=step,
            model=run.model,
            output=run.content,
            tool_calls=list(run.calls),
        )

    async def _async_synthesize_answer(self, goal: str, result: OrchestrationResult) -> str:
        """Async counterpart to :meth:`_synthesize_answer`."""
        transcript = [
            {
                "step": item.step.step_id,
                "worker": item.step.worker,
                "output": item.output,
            }
            for item in result.steps
        ]
        response = await self._client.chat(
            [
                {
                    "role": "system",
                    "content": "Answer the goal using the step results. Reply with text only.",
                },
                {
                    "role": "user",
                    "content": json.dumps({"goal": goal, "results": transcript}, default=str),
                },
            ],
            model=self._planner_model,
        )
        return self._extract_text(response)

    # -- internals --------------------------------------------------------

    def _planner_messages(self, goal: str) -> List[Dict[str, Any]]:
        """Build the planner prompt describing the available workers."""
        roster = []
        for worker in self._workers.values():
            entry: Dict[str, Any] = {"name": worker.name}
            if worker.description:
                entry["description"] = worker.description
            tools = self._scoped_registry(worker).names()
            if tools:
                entry["tools"] = tools
            roster.append(entry)

        system = (
            "You are a planning model. Reply with JSON only, no prose. "
            'Shape: {"steps": [{"worker": "...", "instruction": "..."}]}. '
            "Reference only the worker names listed below."
        )
        user = json.dumps(
            {"goal": goal, "workers": roster, "max_steps": self._max_plan_steps},
            default=str,
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    def _run_step(self, step: PlanStep, prior: Sequence[StepResult]) -> StepResult:
        """Execute one plan step, feeding prior outputs in as context."""
        worker = self._workers[step.worker]
        registry = self._scoped_registry(worker)
        prompt = self._step_prompt(step, prior)

        run: ToolRunResult = run_tool_loop(
            self._client,
            prompt,
            registry,
            max_steps=worker.max_steps,
            model=self._resolve_model(worker),
            system=self._worker_system(worker),
        )
        return StepResult(
            step=step,
            model=run.model,
            output=run.content,
            tool_calls=list(run.calls),
        )

    def _step_prompt(self, step: PlanStep, prior: Sequence[StepResult]) -> str:
        """Render the worker instruction plus the outputs of earlier steps."""
        parts: List[str] = []
        if prior:
            context = [
                {
                    "step": item.step.step_id,
                    "worker": item.step.worker,
                    "output": item.output,
                }
                for item in prior
            ]
            parts.append("Results from earlier steps:\n" + json.dumps(context, default=str))
        parts.append(f"Step {step.step_id}: {step.instruction}")
        return "\n\n".join(parts)

    def _worker_system(self, worker: WorkerSpec) -> Optional[str]:
        """Return the system prompt for *worker*, derived from its description."""
        if worker.system:
            return worker.system
        if worker.description:
            return f"You are the {worker.name} worker. {worker.description}"
        return None

    def _resolve_model(self, worker: WorkerSpec) -> str:
        """Resolve the model for *worker* through the registry."""
        if worker.model:
            return get_model(worker.model).name
        return route(worker.task, prefer_reasoning=worker.prefer_reasoning).name

    def _scoped_registry(self, worker: WorkerSpec) -> ToolRegistry:
        """Return the registry *worker* may use, narrowed by ``allowed_tools``."""
        source = worker.registry
        if source is None:
            return ToolRegistry()
        if worker.allowed_tools is None:
            return source
        scoped = ToolRegistry()
        for name in worker.allowed_tools:
            if name not in source:
                raise OrchestrationError(f"worker {worker.name!r} allows unknown tool {name!r}")
            # Re-register the source callable under the same name so the scoped
            # registry keeps the schema the planner was told about.
            scoped.register(source.dispatch, name=name)
        return scoped

    def _synthesize_answer(self, goal: str, result: OrchestrationResult) -> str:
        """Ask the planner model to fold the step outputs into one answer."""
        transcript = [
            {
                "step": item.step.step_id,
                "worker": item.step.worker,
                "output": item.output,
            }
            for item in result.steps
        ]
        response = self._client.chat(
            [
                {
                    "role": "system",
                    "content": "Answer the goal using the step results. Reply with text only.",
                },
                {
                    "role": "user",
                    "content": json.dumps({"goal": goal, "results": transcript}, default=str),
                },
            ],
            model=self._planner_model,
        )
        return self._extract_text(response)

    def _extract_json(self, response: Any) -> Dict[str, Any]:
        """Pull a JSON object out of a chat response, tolerating code fences."""
        text = self._extract_text(response).strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
            text = text.strip()
        try:
            payload = json.loads(text)
        except (json.JSONDecodeError, ValueError) as exc:
            raise OrchestrationError(f"planner did not return valid JSON: {text!r}") from exc
        if not isinstance(payload, dict):
            raise OrchestrationError(
                f"planner JSON must be an object, got {type(payload).__name__}"
            )
        return payload

    def _extract_text(self, response: Any) -> str:
        """Read the assistant text out of a chat response."""
        if isinstance(response, str):
            return response
        if isinstance(response, dict):
            choices = response.get("choices") or [{}]
            first = choices[0] if isinstance(choices[0], dict) else {}
            message = first.get("message", {})
            content = message.get("content")
            return content if isinstance(content, str) else ""
        content = getattr(response, "content", None)
        return content if isinstance(content, str) else ""
