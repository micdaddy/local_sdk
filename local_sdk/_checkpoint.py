"""Durable session/checkpoint persistence for :mod:`local_sdk.orchestrator`.

Checkpoints are plain JSON documents written atomically (temp file in the same
directory followed by :func:`os.replace`) so an interrupted run can be resumed
without corrupting a previously saved checkpoint.
"""

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from local_sdk.orchestrator import OrchestrationError, PlanStep, StepResult
from local_sdk.tools import ToolCall

__all__ = ["load_checkpoint", "save_checkpoint"]

#: Guards concurrent writers targeting the same checkpoint path.
_write_lock = threading.Lock()

#: Serialises ``PlanStep._explicit_deps`` across JSON round-trips.
_EXPLICIT_DEPS_KEY = "_explicit_deps"


def save_checkpoint(
    path: Union[str, Path],
    goal: str,
    plan: List[PlanStep],
    completed: Dict[int, StepResult],
    board: Dict[str, Any],
) -> None:
    """Atomically write *goal*, *plan*, *completed* results, and *board* to *path*.

    The payload is first written to a unique temporary file in the same
    directory and then moved into place with :func:`os.replace`, so readers
    never observe a partially written checkpoint and concurrent writers
    cannot interleave partial content.
    """
    payload = {
        "version": 1,
        "goal": goal,
        "plan": [_encode_step(step) for step in plan],
        "completed": [
            {
                "step_id": result.step.step_id,
                "result": _encode_result(result),
            }
            for result in sorted(completed.values(), key=lambda item: item.step.step_id)
        ],
        "board": board,
    }
    target = Path(path)
    data = json.dumps(payload, indent=2, default=str)
    with _write_lock:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def load_checkpoint(
    path: Union[str, Path],
    expected_goal: Optional[str] = None,
) -> Tuple[str, List[PlanStep], Dict[int, StepResult], Dict[str, Any]]:
    """Load a checkpoint written by :func:`save_checkpoint`.

    Returns ``(goal, plan, completed, board)``. Raises
    :class:`~local_sdk.orchestrator.OrchestrationError` when the file is
    missing, contains corrupt JSON, or was saved for a different goal than
    *expected_goal*.
    """
    target = Path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise OrchestrationError(f"checkpoint file not found: {target}") from exc
    except OSError as exc:
        raise OrchestrationError(f"checkpoint file is unreadable: {target}: {exc}") from exc

    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        raise OrchestrationError(f"checkpoint file is corrupt: {target}: {exc}") from exc
    if not isinstance(payload, dict):
        raise OrchestrationError(f"checkpoint file is corrupt: {target}: payload is not an object")

    version = payload.get("version", 1)
    if version != 1:
        raise OrchestrationError(
            f"checkpoint file is not supported: {target}: unsupported version {version!r}"
        )

    goal = payload.get("goal")
    if not isinstance(goal, str):
        raise OrchestrationError(f"checkpoint file is corrupt: {target}: missing goal")
    if expected_goal is not None and goal != expected_goal:
        raise OrchestrationError(
            f"checkpoint was saved for a different goal: "
            f"checkpoint={goal!r}, requested={expected_goal!r}"
        )

    raw_plan = payload.get("plan")
    if not isinstance(raw_plan, list):
        raise OrchestrationError(f"checkpoint file is corrupt: {target}: missing plan")
    plan: List[PlanStep] = []
    for entry in raw_plan:
        if not isinstance(entry, dict):
            raise OrchestrationError(f"checkpoint file is corrupt: {target}: invalid plan entry")
        plan.append(_decode_step(entry))

    raw_completed = payload.get("completed", [])
    if not isinstance(raw_completed, list):
        raise OrchestrationError(f"checkpoint file is corrupt: {target}: invalid completed section")
    completed: Dict[int, StepResult] = {}
    for entry in raw_completed:
        if not isinstance(entry, dict) or not isinstance(entry.get("result"), dict):
            raise OrchestrationError(
                f"checkpoint file is corrupt: {target}: invalid completed entry"
            )
        result = _decode_result(entry["result"])
        completed[result.step.step_id] = result

    board = payload.get("board")
    if not isinstance(board, dict):
        raise OrchestrationError(f"checkpoint file is corrupt: {target}: invalid board section")

    return goal, plan, completed, board


def _encode_step(step: PlanStep) -> Dict[str, Any]:
    """Serialise one :class:`PlanStep`, preserving explicit-dependency provenance."""
    return {
        "step_id": step.step_id,
        "worker": step.worker,
        "instruction": step.instruction,
        "depends_on": list(step.depends_on),
        _EXPLICIT_DEPS_KEY: step._explicit_deps,
    }


def _decode_step(entry: Dict[str, Any]) -> PlanStep:
    """Rebuild a :class:`PlanStep` from its checkpoint representation."""
    try:
        return PlanStep(
            step_id=int(entry["step_id"]),
            worker=str(entry["worker"]),
            instruction=str(entry["instruction"]),
            depends_on=[int(dep) for dep in entry.get("depends_on", [])],
            _explicit_deps=bool(entry.get(_EXPLICIT_DEPS_KEY, False)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise OrchestrationError(f"checkpoint file is corrupt: invalid plan step: {exc}") from exc


def _encode_result(result: StepResult) -> Dict[str, Any]:
    """Serialise one :class:`StepResult`."""
    return {
        "step": _encode_step(result.step),
        "model": result.model,
        "output": result.output,
        "tool_calls": [
            {
                "name": call.name,
                "arguments": call.arguments,
                "result": call.result,
                "error": call.error,
            }
            for call in result.tool_calls
        ],
        "revisions": result.revisions,
        "parsed": result.parsed,
        "duration_ms": result.duration_ms,
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "total_tokens": result.total_tokens,
        "tokens_per_sec": result.tokens_per_sec,
    }


def _decode_result(entry: Dict[str, Any]) -> StepResult:
    """Rebuild a :class:`StepResult` from its checkpoint representation."""
    raw_step = entry.get("step")
    if not isinstance(raw_step, dict):
        raise OrchestrationError("checkpoint file is corrupt: completed result has no step")
    step = _decode_step(raw_step)
    tool_calls: List[ToolCall] = []
    for raw_call in entry.get("tool_calls", []) or []:
        if not isinstance(raw_call, dict):
            raise OrchestrationError("checkpoint file is corrupt: invalid tool call entry")
        tool_calls.append(
            ToolCall(
                name=str(raw_call.get("name", "")),
                arguments=raw_call.get("arguments") or {},
                result=raw_call.get("result"),
                error=raw_call.get("error"),
            )
        )
    revisions = entry.get("revisions", 0)
    try:
        revisions = int(revisions)
    except (TypeError, ValueError) as exc:
        raise OrchestrationError(f"checkpoint file is corrupt: invalid revisions: {exc}") from exc
    return StepResult(
        step=step,
        model=str(entry.get("model", "")),
        output=str(entry.get("output", "")),
        tool_calls=tool_calls,
        revisions=revisions,
        parsed=entry.get("parsed"),
        duration_ms=float(entry.get("duration_ms", 0.0) or 0.0),
        prompt_tokens=int(entry.get("prompt_tokens", 0) or 0),
        completion_tokens=int(entry.get("completion_tokens", 0) or 0),
        total_tokens=int(entry.get("total_tokens", 0) or 0),
        tokens_per_sec=float(entry.get("tokens_per_sec", 0.0) or 0.0),
    )
