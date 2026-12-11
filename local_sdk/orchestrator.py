"""Planner -> Worker orchestration built on :mod:`local_sdk.tools`.

A planner model turns a free-form goal into a DAG of steps, each bound to a
named worker. Independent steps run concurrently in waves, and workers may
optionally attach a critic worker to review and request revisions before a
step completes.
"""

import asyncio
import concurrent.futures
import json
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

#: Maximum characters of a previous draft quoted back into a revision prompt.
from local_sdk._worker_runtime import (
    async_run_with_fallback,
    build_runtime_registry,
    run_with_fallback,
    validate_json_schema,
)
from local_sdk.client import Client, ClientError
from local_sdk.models import get_model, route
from local_sdk.tools import (
    ToolCall,
    ToolRegistry,
    ToolRunResult,
)

__all__ = [
    "OrchestrationError",
    "OrchestrationEvent",
    "OrchestrationResult",
    "PlanStep",
    "PlannerWorkerOrchestrator",
    "StepResult",
    "WorkerSpec",
]

#: Maximum character length of a previous draft quoted in revision prompts.
_MAX_REVISION_DRAFT_CHARS = 4000

#: Task tag used when routing the planner model.
_PLANNING_TASK = "chat"

#: Fence pattern stripped when extracting JSON from chat responses.
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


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

    max_steps: int = 24
    """Upper bound on tool-calling iterations for one step."""

    reviewer: Optional[str] = None
    """Optional registered worker name that critiques this worker's output."""

    review_criteria: Optional[str] = None
    """Optional rubric given to ``reviewer`` when evaluating drafts."""

    max_revisions: int = 2
    """Maximum total revision passes across ``output_schema`` and ``reviewer`` checks."""

    can_read_state: bool = False
    """Expose ``state_keys`` and ``state_read`` blackboard tools."""

    can_write_state: bool = False
    """Expose ``state_write`` blackboard tool."""

    output_schema: Optional[Dict[str, Any]] = None
    """Optional JSON Schema dict the worker output must conform to."""

    max_retries: int = 0
    """Retries on :class:`ClientError` before failing or escalating."""

    fallback_model: Optional[str] = None
    """Optional model name used if primary attempts fail."""


@dataclass
class PlanStep:
    """One unit of work the planner assigned to a worker."""

    step_id: int
    """One-based position in the plan."""

    worker: str
    """Name of the :class:`WorkerSpec` that owns the step."""

    instruction: str
    """Natural-language instruction handed to the worker."""

    depends_on: List[int] = field(default_factory=list)
    """Prerequisite ``step_id`` values that must finish before this step runs."""

    _explicit_deps: bool = field(default=False, repr=False, compare=False)


@dataclass
class StepResult:
    """Outcome of running a single :class:`PlanStep`."""

    step: PlanStep
    """The step that was executed."""

    model: str = ""
    """Model that answered the step."""

    output: str = ""
    """Final text produced by the worker."""

    tool_calls: List[ToolCall] = field(default_factory=list)
    """Tool invocations the worker made while answering."""

    revisions: int = 0
    """Number of critic-driven revision passes performed for this step."""

    parsed: Any = None
    """Parsed JSON payload when :attr:`WorkerSpec.output_schema` is set."""

    duration_ms: float = 0.0
    """Wall-clock milliseconds spent executing the step (all iterations)."""

    prompt_tokens: int = 0
    """Total prompt tokens reported across every worker iteration."""

    completion_tokens: int = 0
    """Total completion tokens reported across every worker iteration."""

    total_tokens: int = 0
    """Total tokens reported across every worker iteration."""

    tokens_per_sec: float = 0.0
    """Completion throughput, preferring the server-reported prediction rate."""


@dataclass
class OrchestrationResult:
    """Outcome of :meth:`PlannerWorkerOrchestrator.run`."""

    goal: str
    """The goal the orchestrator was given."""

    plan: List[PlanStep] = field(default_factory=list)
    """Every step the planner produced."""

    steps: List[StepResult] = field(default_factory=list)
    """Per-step outcomes, in completion order."""

    answer: str = ""
    """Synthesized answer, or the last step output when synthesis is off."""

    state: Dict[str, Any] = field(default_factory=dict)
    """Final snapshot of the shared blackboard state."""

    total_duration_ms: float = 0.0
    """Sum of every step's wall-clock duration in milliseconds."""

    total_prompt_tokens: int = 0
    """Sum of prompt tokens across all steps."""

    total_completion_tokens: int = 0
    """Sum of completion tokens across all steps."""

    total_tokens: int = 0
    """Sum of total tokens across all steps."""

    def summary(self) -> str:
        """Human-readable one-line telemetry summary of the run."""
        return (
            f"{len(self.steps)} step(s) | "
            f"{self.total_duration_ms:.0f} ms | "
            f"prompt={self.total_prompt_tokens} completion={self.total_completion_tokens} "
            f"total={self.total_tokens} tokens"
        )


@dataclass
class OrchestrationEvent:
    """Progress event emitted during :meth:`PlannerWorkerOrchestrator.run`."""

    type: str
    """Event kind (``plan_ready``, ``step_start``, ``step_revision``, ``step_done``, ``final``)."""

    plan: Optional[List[PlanStep]] = None
    """Populated on ``plan_ready``."""

    step: Optional[PlanStep] = None
    """Populated on ``step_start``, ``step_revision``, and ``step_done``."""

    model: str = ""
    """Resolved model name associated with the event."""

    step_result: Optional[StepResult] = None
    """Populated on ``step_done``."""

    result: Optional[OrchestrationResult] = None
    """Populated on ``final``."""

    feedback: str = ""
    """Reviewer critique populated on ``step_revision``."""

    attempt: int = 0
    """Revision attempt number (1-based) populated on ``step_revision``."""


class PlannerWorkerOrchestrator:
    """Plan a goal into a DAG of worker steps and execute them in waves.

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
        max_parallel_workers: int = 4,
    ) -> None:
        """Bind *client* to *workers* and validate worker and reviewer references."""
        if max_plan_steps < 1:
            raise OrchestrationError("max_plan_steps must be >= 1")
        if max_parallel_workers < 1:
            raise OrchestrationError("max_parallel_workers must be >= 1")

        self._client = client
        self._workers: Dict[str, WorkerSpec] = {}
        for worker in workers:
            if worker.name in self._workers:
                raise OrchestrationError(f"duplicate worker name: {worker.name!r}")
            if worker.max_revisions < 0:
                raise OrchestrationError(f"worker {worker.name!r} max_revisions must be >= 0")
            if worker.max_retries < 0:
                raise OrchestrationError(f"worker {worker.name!r} max_retries must be >= 0")
            if worker.fallback_model is not None:
                get_model(worker.fallback_model)
            self._workers[worker.name] = worker
        if not self._workers:
            raise OrchestrationError("at least one worker is required")

        for worker in self._workers.values():
            if worker.reviewer is not None:
                if worker.reviewer not in self._workers:
                    known = ", ".join(sorted(self._workers))
                    raise OrchestrationError(
                        f"worker {worker.name!r} references unknown reviewer "
                        f"{worker.reviewer!r}; expected one of: {known}"
                    )
                if worker.reviewer == worker.name:
                    raise OrchestrationError(f"worker {worker.name!r} cannot be its own reviewer")

        # Build scoped registries up front so an unknown ``allowed_tools`` entry fails
        # here rather than inside a worker thread mid-run.
        self._registries: Dict[str, ToolRegistry] = {}

        self._planner_model = planner_model or route(_PLANNING_TASK, prefer_reasoning=True).name
        self._max_plan_steps = max_plan_steps
        self._synthesize = synthesize
        self._max_parallel_workers = max_parallel_workers

    @property
    def planner_model(self) -> str:
        """Model name used to build plans."""
        return self._planner_model

    @property
    def worker_names(self) -> List[str]:
        """Names of the registered workers, in declaration order."""
        return list(self._workers)

    def plan(self, goal: str) -> List[PlanStep]:
        """Ask the planner model for a step DAG and validate it."""
        self._validate_registries()
        if not goal.strip():
            raise OrchestrationError("goal must not be empty")

        response = self._client.chat(
            self._planner_messages(goal),
            model=self._planner_model,
        )
        return self._parse_plan(response)

    def _validate_registries(self) -> None:
        """Build and validate scoped tool registries for every worker."""
        if not self._registries:
            self._registries = {
                name: self._scoped_registry(worker) for name, worker in self._workers.items()
            }

    def run(
        self,
        goal: str,
        *,
        on_event: Optional[Callable[[OrchestrationEvent], None]] = None,
        initial_state: Optional[Dict[str, Any]] = None,
        checkpoint_path: Optional[Union[str, Path]] = None,
    ) -> OrchestrationResult:
        """Plan *goal*, execute ready step waves, and synthesize a final answer.

        When *checkpoint_path* points at an existing checkpoint saved for the
        same goal, previously completed steps and the blackboard are restored
        instead of being re-executed; a fresh checkpoint is written after each
        wave.
        """
        self._validate_registries()
        board: Dict[str, Any] = dict(initial_state) if initial_state else {}
        completed: Dict[int, StepResult] = {}
        if checkpoint_path is not None:
            goal, plan, completed, saved_board = self._load_checkpoint(
                checkpoint_path, goal, on_event
            )
            board.update(saved_board)
        else:
            plan = self.plan(goal)
        self._emit(
            on_event,
            OrchestrationEvent(type="plan_ready", plan=list(plan), model=self._planner_model),
        )
        board_lock = threading.Lock()
        result = OrchestrationResult(goal=goal, plan=plan, state=board)
        result.steps.extend(completed[step_id] for step_id in sorted(completed))
        remaining: List[PlanStep] = [step for step in plan if step.step_id not in completed]

        while remaining:
            if not any(s._explicit_deps for s in plan):
                wave = [remaining[0]]
            else:
                wave = [
                    step for step in remaining if all(dep in completed for dep in step.depends_on)
                ]
            if not wave:
                raise OrchestrationError("unresolvable step dependencies in plan")

            for step in wave:
                worker_model = self._resolve_model(self._workers[step.worker])
                self._emit(
                    on_event, OrchestrationEvent(type="step_start", step=step, model=worker_model)
                )

            if len(wave) == 1:
                step = wave[0]
                wave_results = [self._run_step(step, completed, board, board_lock)]
            else:
                workers_count = min(len(wave), self._max_parallel_workers)
                with concurrent.futures.ThreadPoolExecutor(max_workers=workers_count) as pool:
                    futures = [
                        pool.submit(self._run_step, step, dict(completed), board, board_lock)
                        for step in wave
                    ]
                    wave_results = [fut.result() for fut in futures]

            for step_result, step_events in wave_results:
                completed[step_result.step.step_id] = step_result
                result.steps.append(step_result)
                # Emitted here, on the calling thread, so ``on_event`` is never invoked
                # concurrently from worker threads.
                for event in step_events:
                    self._emit(on_event, event)
                self._emit(
                    on_event,
                    OrchestrationEvent(
                        type="step_done",
                        step=step_result.step,
                        model=step_result.model,
                        step_result=step_result,
                    ),
                )

            done_ids = {step.step_id for step in wave}
            remaining = [step for step in remaining if step.step_id not in done_ids]

            if checkpoint_path is not None:
                self._save_checkpoint(checkpoint_path, goal, plan, completed, board)
                self._emit(
                    on_event,
                    OrchestrationEvent(
                        type="checkpoint_saved",
                        model=self._planner_model,
                        result=result,
                    ),
                )

        with board_lock:
            result.state = dict(board)
        if self._synthesize:
            result.answer = self._synthesize_answer(goal, result)
        else:
            result.answer = result.steps[-1].output if result.steps else ""
        result.total_duration_ms = sum(s.duration_ms for s in result.steps)
        result.total_prompt_tokens = sum(s.prompt_tokens for s in result.steps)
        result.total_completion_tokens = sum(s.completion_tokens for s in result.steps)
        result.total_tokens = sum(s.total_tokens for s in result.steps)
        self._emit(
            on_event, OrchestrationEvent(type="final", model=self._planner_model, result=result)
        )
        return result

    async def async_plan(self, goal: str) -> List[PlanStep]:
        """Async counterpart to :meth:`plan` for :class:`~local_sdk.client.AsyncClient`."""
        self._validate_registries()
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
        initial_state: Optional[Dict[str, Any]] = None,
        checkpoint_path: Optional[Union[str, Path]] = None,
    ) -> OrchestrationResult:
        """Async counterpart to :meth:`run` for :class:`~local_sdk.client.AsyncClient`.

        Supports the same *checkpoint_path* resume semantics as :meth:`run`.
        """
        self._validate_registries()
        board: Dict[str, Any] = dict(initial_state) if initial_state else {}
        completed: Dict[int, StepResult] = {}
        if checkpoint_path is not None:
            goal, plan, completed, saved_board = await self._async_load_checkpoint(
                checkpoint_path, goal, on_event
            )
            board.update(saved_board)
        else:
            plan = await self.async_plan(goal)
        self._emit(
            on_event,
            OrchestrationEvent(type="plan_ready", plan=list(plan), model=self._planner_model),
        )
        board_lock = threading.Lock()
        result = OrchestrationResult(goal=goal, plan=plan, state=board)
        result.steps.extend(completed[step_id] for step_id in sorted(completed))
        remaining: List[PlanStep] = [step for step in plan if step.step_id not in completed]
        semaphore = asyncio.Semaphore(self._max_parallel_workers)

        async def _bounded_step(step: PlanStep) -> Tuple[StepResult, List[OrchestrationEvent]]:
            async with semaphore:
                return await self._async_run_step(step, dict(completed), board, board_lock)

        while remaining:
            if not any(s._explicit_deps for s in plan):
                wave = [remaining[0]]
            else:
                wave = [
                    step for step in remaining if all(dep in completed for dep in step.depends_on)
                ]
            if not wave:
                raise OrchestrationError("unresolvable step dependencies in plan")

            for step in wave:
                worker_model = self._resolve_model(self._workers[step.worker])
                self._emit(
                    on_event, OrchestrationEvent(type="step_start", step=step, model=worker_model)
                )

            wave_results = await asyncio.gather(*(_bounded_step(step) for step in wave))

            for step_result, step_events in wave_results:
                completed[step_result.step.step_id] = step_result
                result.steps.append(step_result)
                for event in step_events:
                    self._emit(on_event, event)
                self._emit(
                    on_event,
                    OrchestrationEvent(
                        type="step_done",
                        step=step_result.step,
                        model=step_result.model,
                        step_result=step_result,
                    ),
                )

            done_ids = {step.step_id for step in wave}
            remaining = [step for step in remaining if step.step_id not in done_ids]

            if checkpoint_path is not None:
                self._save_checkpoint(checkpoint_path, goal, plan, completed, board)
                self._emit(
                    on_event,
                    OrchestrationEvent(
                        type="checkpoint_saved",
                        model=self._planner_model,
                        result=result,
                    ),
                )

        with board_lock:
            result.state = dict(board)
        if self._synthesize:
            result.answer = await self._async_synthesize_answer(goal, result)
        else:
            result.answer = result.steps[-1].output if result.steps else ""
        result.total_duration_ms = sum(s.duration_ms for s in result.steps)
        result.total_prompt_tokens = sum(s.prompt_tokens for s in result.steps)
        result.total_completion_tokens = sum(s.completion_tokens for s in result.steps)
        result.total_tokens = sum(s.total_tokens for s in result.steps)
        self._emit(
            on_event, OrchestrationEvent(type="final", model=self._planner_model, result=result)
        )
        return result

    def resume(
        self,
        checkpoint_path: Union[str, Path],
        *,
        on_event: Optional[Callable[[OrchestrationEvent], None]] = None,
    ) -> OrchestrationResult:
        """Resume an interrupted :meth:`run` from *checkpoint_path*."""
        from local_sdk._checkpoint import load_checkpoint

        saved_goal, _, _, _ = load_checkpoint(checkpoint_path)
        return self.run(saved_goal, on_event=on_event, checkpoint_path=checkpoint_path)

    async def async_resume(
        self,
        checkpoint_path: Union[str, Path],
        *,
        on_event: Optional[Callable[[OrchestrationEvent], None]] = None,
    ) -> OrchestrationResult:
        """Resume an interrupted :meth:`async_run` from *checkpoint_path*."""
        from local_sdk._checkpoint import load_checkpoint

        saved_goal, _, _, _ = load_checkpoint(checkpoint_path)
        return await self.async_run(saved_goal, on_event=on_event, checkpoint_path=checkpoint_path)

    def _load_checkpoint(
        self,
        checkpoint_path: Union[str, Path],
        goal: str,
        on_event: Optional[Callable[[OrchestrationEvent], None]],
    ) -> Tuple[str, List[PlanStep], Dict[int, StepResult], Dict[str, Any]]:
        from local_sdk._checkpoint import load_checkpoint

        target = Path(checkpoint_path)
        if not target.exists():
            return goal, self.plan(goal), {}, {}
        saved_goal, plan, completed, board = load_checkpoint(target, expected_goal=goal)
        self._emit(
            on_event,
            OrchestrationEvent(
                type="checkpoint_loaded",
                plan=list(plan),
                model=self._planner_model,
            ),
        )
        return saved_goal, plan, completed, board

    async def _async_load_checkpoint(
        self,
        checkpoint_path: Union[str, Path],
        goal: str,
        on_event: Optional[Callable[[OrchestrationEvent], None]],
    ) -> Tuple[str, List[PlanStep], Dict[int, StepResult], Dict[str, Any]]:
        from local_sdk._checkpoint import load_checkpoint

        target = Path(checkpoint_path)
        if not target.exists():
            return goal, await self.async_plan(goal), {}, {}
        saved_goal, plan, completed, board = load_checkpoint(target, expected_goal=goal)
        self._emit(
            on_event,
            OrchestrationEvent(
                type="checkpoint_loaded",
                plan=list(plan),
                model=self._planner_model,
            ),
        )
        return saved_goal, plan, completed, board

    @staticmethod
    def _save_checkpoint(
        checkpoint_path: Union[str, Path],
        goal: str,
        plan: List[PlanStep],
        completed: Dict[int, StepResult],
        board: Dict[str, Any],
    ) -> None:
        from local_sdk._checkpoint import save_checkpoint

        save_checkpoint(checkpoint_path, goal, plan, completed, board)

    @staticmethod
    def _emit(
        on_event: Optional[Callable[[OrchestrationEvent], None]],
        event: OrchestrationEvent,
    ) -> None:
        """Invoke *on_event* when provided."""
        if on_event is not None:
            on_event(event)

    def _parse_plan(self, response: Any) -> List[PlanStep]:
        """Validate a planner response into a cycle-free list of :class:`PlanStep` items."""
        payload = self._extract_json(response)
        raw_steps = payload.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise OrchestrationError("planner returned no steps")
        if len(raw_steps) > self._max_plan_steps:
            raise OrchestrationError(
                f"planner returned {len(raw_steps)} steps; max_plan_steps is {self._max_plan_steps}"
            )

        steps: List[PlanStep] = []
        seen_ids: Set[int] = set()
        for index, raw in enumerate(raw_steps, start=1):
            if not isinstance(raw, dict):
                raise OrchestrationError(f"plan step {index} is not an object")
            raw_id = raw.get("step_id", index)
            if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id < 1:
                raise OrchestrationError(f"plan step {index} has invalid step_id: {raw_id!r}")
            if raw_id in seen_ids:
                raise OrchestrationError(f"duplicate step_id {raw_id} in plan")
            seen_ids.add(raw_id)

            worker_name = str(raw.get("worker", "")).strip()
            instruction = str(raw.get("instruction", "")).strip()
            if not instruction:
                raise OrchestrationError(f"plan step {raw_id} has no instruction")
            if worker_name not in self._workers:
                known = ", ".join(sorted(self._workers))
                raise OrchestrationError(
                    f"planner referenced unknown worker {worker_name!r}; expected one of: {known}"
                )

            explicit_deps = "depends_on" in raw
            raw_deps = raw.get("depends_on", [])
            if raw_deps is None:
                raw_deps = []
            if not isinstance(raw_deps, list):
                raise OrchestrationError(f"plan step {raw_id} depends_on must be a list")
            deps: List[int] = []
            for dep in raw_deps:
                if not isinstance(dep, int) or isinstance(dep, bool):
                    raise OrchestrationError(
                        f"plan step {raw_id} has non-integer dependency {dep!r}"
                    )
                if dep == raw_id:
                    raise OrchestrationError(f"plan step {raw_id} cannot depend on itself")
                if dep not in deps:
                    deps.append(dep)

            steps.append(
                PlanStep(
                    step_id=raw_id,
                    worker=worker_name,
                    instruction=instruction,
                    depends_on=deps,
                    _explicit_deps=explicit_deps,
                )
            )

        self._validate_dag(steps)
        return steps

    @staticmethod
    def _validate_dag(steps: Sequence[PlanStep]) -> None:
        """Verify all ``depends_on`` IDs exist and contain no cycles (iterative Kahn)."""
        by_id = {step.step_id: step for step in steps}
        for step in steps:
            for dep in step.depends_on:
                if dep not in by_id:
                    raise OrchestrationError(
                        f"plan step {step.step_id} depends on unknown step {dep}"
                    )

        # Kahn's algorithm: peel off nodes whose dependencies are all resolved. Anything
        # left over sits on a cycle. Iterative so deep plans cannot exhaust the stack.
        indegree: Dict[int, int] = {step_id: 0 for step_id in by_id}
        dependents: Dict[int, List[int]] = {step_id: [] for step_id in by_id}
        for step in steps:
            for dep in step.depends_on:
                indegree[step.step_id] += 1
                dependents[dep].append(step.step_id)

        ready = [step_id for step_id in by_id if indegree[step_id] == 0]
        resolved = 0
        while ready:
            step_id = ready.pop()
            resolved += 1
            for child in dependents[step_id]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)

        if resolved != len(by_id):
            raise OrchestrationError("planner returned cyclic step dependencies")

    @staticmethod
    def _step_telemetry(raw: Any, duration_ms: float) -> Tuple[int, int, int, float]:
        """Extract usage counters and tokens/sec from a raw worker response."""
        inner = getattr(raw, "raw", raw)
        if isinstance(inner, dict) and isinstance(inner.get("raw"), dict):
            inner = inner["raw"]
        payload = inner if isinstance(inner, dict) else {}
        usage = payload.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        prompt = int(usage.get("prompt_tokens", 0) or 0)
        completion = int(usage.get("completion_tokens", 0) or 0)
        total = int(usage.get("total_tokens", 0) or 0)
        timings = payload.get("timings")
        timings = timings if isinstance(timings, dict) else {}
        tps = timings.get("predicted_per_second")
        if tps is None:
            tps = completion / (duration_ms / 1000) if duration_ms > 0 and completion else 0.0
        return prompt, completion, total, float(tps)

    async def _async_run_step(
        self,
        step: PlanStep,
        completed: Dict[int, StepResult],
        board: Optional[Dict[str, Any]] = None,
        board_lock: Optional[threading.Lock] = None,
    ) -> Tuple[StepResult, List[OrchestrationEvent]]:
        """Execute one plan step with blackboard tools, schema checks, and retries."""
        worker = self._workers[step.worker]
        registry = build_runtime_registry(
            self._registries[step.worker],
            board,
            board_lock,
            can_read=worker.can_read_state,
            can_write=worker.can_write_state,
        )
        base_prompt = self._step_prompt(step, completed)
        prompt = base_prompt
        worker_model = self._resolve_model(worker)
        all_calls: List[ToolCall] = []
        revisions = 0
        events: List[OrchestrationEvent] = []
        t0 = time.perf_counter()
        prompt_tokens = completion_tokens = total_tokens = 0
        tokens_per_sec = 0.0

        def _on_retry(attempt: int, retry_model: str, err: str) -> None:
            events.append(
                OrchestrationEvent(
                    type="step_retry",
                    step=step,
                    model=retry_model,
                    feedback=err,
                    attempt=attempt,
                )
            )

        while True:
            run: ToolRunResult = await async_run_with_fallback(
                self._client,
                prompt,
                registry,
                primary_model=worker_model,
                max_retries=worker.max_retries,
                fallback_model=worker.fallback_model,
                max_steps=worker.max_steps,
                system=self._worker_system(worker),
                on_retry=_on_retry,
            )
            all_calls.extend(run.calls)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            p, c, t, tps = self._step_telemetry(run.raw or {}, elapsed_ms)
            prompt_tokens += p
            completion_tokens += c
            total_tokens += t
            tokens_per_sec = tps

            parsed, schema_err = self._check_output_schema(worker, run.content)
            if schema_err is not None:
                if revisions >= worker.max_revisions:
                    raise OrchestrationError(
                        f"step {step.step_id} ({worker.name}) failed output_schema: {schema_err}"
                    )
                revisions += 1
                events.append(
                    OrchestrationEvent(
                        type="step_revision",
                        step=step,
                        model=run.model,
                        feedback=schema_err,
                        attempt=revisions,
                    )
                )
                prompt = self._revision_prompt(base_prompt, run.content, schema_err)
                continue

            if worker.reviewer is None or revisions >= worker.max_revisions:
                return (
                    StepResult(
                        step=step,
                        model=run.model,
                        output=run.content,
                        tool_calls=all_calls,
                        revisions=revisions,
                        parsed=parsed,
                        duration_ms=elapsed_ms,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        tokens_per_sec=tokens_per_sec,
                    ),
                    events,
                )

            approved, feedback = await self._async_review_draft(worker, step, run.content)
            if approved:
                return (
                    StepResult(
                        step=step,
                        model=run.model,
                        output=run.content,
                        tool_calls=all_calls,
                        revisions=revisions,
                        parsed=parsed,
                        duration_ms=elapsed_ms,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        tokens_per_sec=tokens_per_sec,
                    ),
                    events,
                )

            revisions += 1
            events.append(
                OrchestrationEvent(
                    type="step_revision",
                    step=step,
                    model=run.model,
                    feedback=feedback,
                    attempt=revisions,
                )
            )
            prompt = self._revision_prompt(base_prompt, run.content, feedback)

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

    def _planner_messages(self, goal: str) -> List[Dict[str, Any]]:
        """Build the planner prompt describing the available workers and DAG format."""
        roster = []
        for worker in self._workers.values():
            entry: Dict[str, Any] = {"name": worker.name}
            if worker.description:
                entry["description"] = worker.description
            tools = list(self._registries[worker.name].names())
            if worker.can_read_state:
                tools.extend(["state_keys", "state_read"])
            if worker.can_write_state:
                tools.append("state_write")
            if tools:
                entry["tools"] = tools
            if worker.output_schema is not None:
                entry["output_schema"] = worker.output_schema
            roster.append(entry)

        system = (
            "You are a planning model. Reply with JSON only, no prose. "
            'Shape: {"steps": [{"step_id": 1, "worker": "...", "instruction": "...", '
            '"depends_on": []}]}. '
            "Use depends_on with prerequisite step_id integers so independent steps run in "
            "parallel. Reference only the worker names listed below."
        )
        user = json.dumps(
            {"goal": goal, "workers": roster, "max_steps": self._max_plan_steps},
            default=str,
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    def _run_step(
        self,
        step: PlanStep,
        completed: Dict[int, StepResult],
        board: Optional[Dict[str, Any]] = None,
        board_lock: Optional[threading.Lock] = None,
    ) -> Tuple[StepResult, List[OrchestrationEvent]]:
        """Execute one plan step with blackboard tools, schema checks, and retries."""
        worker = self._workers[step.worker]
        registry = build_runtime_registry(
            self._registries[step.worker],
            board,
            board_lock,
            can_read=worker.can_read_state,
            can_write=worker.can_write_state,
        )
        base_prompt = self._step_prompt(step, completed)
        prompt = base_prompt
        worker_model = self._resolve_model(worker)
        all_calls: List[ToolCall] = []
        revisions = 0
        events: List[OrchestrationEvent] = []
        t0 = time.perf_counter()
        prompt_tokens = completion_tokens = total_tokens = 0
        tokens_per_sec = 0.0

        def _on_retry(attempt: int, retry_model: str, err: str) -> None:
            events.append(
                OrchestrationEvent(
                    type="step_retry",
                    step=step,
                    model=retry_model,
                    feedback=err,
                    attempt=attempt,
                )
            )

        while True:
            run: ToolRunResult = run_with_fallback(
                self._client,
                prompt,
                registry,
                primary_model=worker_model,
                max_retries=worker.max_retries,
                fallback_model=worker.fallback_model,
                max_steps=worker.max_steps,
                system=self._worker_system(worker),
                on_retry=_on_retry,
            )
            all_calls.extend(run.calls)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            p, c, t, tps = self._step_telemetry(run.raw or {}, elapsed_ms)
            prompt_tokens += p
            completion_tokens += c
            total_tokens += t
            tokens_per_sec = tps

            parsed, schema_err = self._check_output_schema(worker, run.content)
            if schema_err is not None:
                if revisions >= worker.max_revisions:
                    raise OrchestrationError(
                        f"step {step.step_id} ({worker.name}) failed output_schema: {schema_err}"
                    )
                revisions += 1
                events.append(
                    OrchestrationEvent(
                        type="step_revision",
                        step=step,
                        model=run.model,
                        feedback=schema_err,
                        attempt=revisions,
                    )
                )
                prompt = self._revision_prompt(base_prompt, run.content, schema_err)
                continue

            if worker.reviewer is None or revisions >= worker.max_revisions:
                return (
                    StepResult(
                        step=step,
                        model=run.model,
                        output=run.content,
                        tool_calls=all_calls,
                        revisions=revisions,
                        parsed=parsed,
                        duration_ms=elapsed_ms,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        tokens_per_sec=tokens_per_sec,
                    ),
                    events,
                )

            approved, feedback = self._review_draft(worker, step, run.content)
            if approved:
                return (
                    StepResult(
                        step=step,
                        model=run.model,
                        output=run.content,
                        tool_calls=all_calls,
                        revisions=revisions,
                        parsed=parsed,
                        duration_ms=elapsed_ms,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                        tokens_per_sec=tokens_per_sec,
                    ),
                    events,
                )

            revisions += 1
            events.append(
                OrchestrationEvent(
                    type="step_revision",
                    step=step,
                    model=run.model,
                    feedback=feedback,
                    attempt=revisions,
                )
            )
            prompt = self._revision_prompt(base_prompt, run.content, feedback)

    def _check_output_schema(self, worker: WorkerSpec, content: str) -> Tuple[Any, Optional[str]]:
        """Validate *content* against ``worker.output_schema`` when configured."""
        if worker.output_schema is None:
            return None, None
        try:
            parsed = self._extract_json(content)
        except OrchestrationError as exc:
            return None, f"Output must be valid JSON matching schema: {exc}"
        err = validate_json_schema(parsed, worker.output_schema)
        if err is not None:
            return None, f"Output JSON did not match schema: {err}"
        return parsed, None

    def _review_draft(
        self,
        worker: WorkerSpec,
        step: PlanStep,
        draft: str,
    ) -> Tuple[bool, str]:
        """Ask *worker*'s reviewer to approve or critique *draft*."""
        reviewer_name = worker.reviewer or ""
        reviewer = self._workers[reviewer_name]
        messages = self._review_messages(worker, reviewer, step, draft)
        response = self._client.chat(messages, model=self._resolve_model(reviewer))
        return self._parse_review(response)

    async def _async_review_draft(
        self,
        worker: WorkerSpec,
        step: PlanStep,
        draft: str,
    ) -> Tuple[bool, str]:
        """Async counterpart to :meth:`_review_draft`."""
        reviewer_name = worker.reviewer or ""
        reviewer = self._workers[reviewer_name]
        messages = self._review_messages(worker, reviewer, step, draft)
        response = await self._client.chat(messages, model=self._resolve_model(reviewer))
        return self._parse_review(response)

    def _review_messages(
        self,
        worker: WorkerSpec,
        reviewer: WorkerSpec,
        step: PlanStep,
        draft: str,
    ) -> List[Dict[str, Any]]:
        """Build the critic prompt for *reviewer*."""
        system = reviewer.system or (
            f"You are the {reviewer.name} reviewer. Evaluate the worker's draft against the "
            "instruction and criteria. Reply with JSON only: "
            '{"approved": true or false, "feedback": "concise actionable critique"}.'
        )
        payload: Dict[str, Any] = {
            "worker": worker.name,
            "instruction": step.instruction,
            "draft": draft,
        }
        if worker.review_criteria:
            payload["criteria"] = worker.review_criteria
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload, default=str)},
        ]

    def _parse_review(self, response: Any) -> Tuple[bool, str]:
        """Parse reviewer JSON into ``(approved, feedback)``.

        Malformed reviewer output is treated as a rejection rather than aborting the
        run, so one bad critique cannot discard an otherwise valid plan.
        """
        raw = self._extract_text(response).strip()
        try:
            payload = self._extract_json(response)
        except OrchestrationError:
            return False, raw or "Please address missing requirements and improve accuracy."
        approved = bool(payload.get("approved", False))
        feedback = str(payload.get("feedback", "")).strip()
        if not approved and not feedback:
            feedback = "Please address missing requirements and improve accuracy."
        return approved, feedback

    @staticmethod
    def _revision_prompt(base_prompt: str, draft: str, feedback: str) -> str:
        """Append previous draft and critic feedback to *base_prompt*.

        The quoted draft is truncated so repeated revisions cannot push the prompt
        past the model's context window.
        """
        quoted = draft
        if len(quoted) > _MAX_REVISION_DRAFT_CHARS:
            quoted = quoted[:_MAX_REVISION_DRAFT_CHARS] + "\n[... draft truncated ...]"
        return (
            f"{base_prompt}\n\n"
            f"Previous draft:\n{quoted}\n\n"
            f"Reviewer feedback (revise your answer to address this):\n{feedback}"
        )

    def _step_prompt(self, step: PlanStep, completed: Dict[int, StepResult]) -> str:
        """Render the worker instruction plus outputs from prerequisite steps."""
        parts: List[str] = []
        if step.depends_on or step._explicit_deps:
            relevant = [completed[dep] for dep in step.depends_on if dep in completed]
        else:
            relevant = [completed[sid] for sid in sorted(completed)]

        if relevant:
            context = [
                {
                    "step": item.step.step_id,
                    "worker": item.step.worker,
                    "output": item.output,
                }
                for item in relevant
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
        """Resolve *worker*'s explicit model or route via its task tag."""
        if worker.model:
            return get_model(worker.model).name
        needs_tools = (
            bool(self._registries[worker.name].names())
            or worker.can_read_state
            or worker.can_write_state
        )
        return route(
            worker.task, prefer_reasoning=worker.prefer_reasoning, require_tools=needs_tools
        ).name

    def _scoped_registry(self, worker: WorkerSpec) -> ToolRegistry:
        """Return the registry *worker* may use, narrowed by ``allowed_tools``.

        Called from ``__init__`` so an unknown tool name is reported before any step
        runs, rather than from inside a worker thread.
        """
        source = worker.registry
        if source is None:
            return ToolRegistry()
        if worker.allowed_tools is None:
            return source
        scoped = ToolRegistry()
        for name in worker.allowed_tools:
            if name not in source:
                raise OrchestrationError(f"worker {worker.name!r} allows unknown tool {name!r}")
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
