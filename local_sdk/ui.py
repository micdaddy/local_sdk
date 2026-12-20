"""Zero-dependency local web dashboard for ``python -m local_sdk ui``.

Serves a single-page dark-mode HTML/JS app plus a small JSON/SSE API built
entirely on the standard library (``http.server``, ``json``, ``threading``).
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from local_sdk.client import Client
from local_sdk.models import (
    _USER_MODELS,
    ModelSpec,
    UnknownModel,
    auto_model_roots,
    default_models_file,
    discover_models,
    get_model,
    list_models,
    register_model,
    save_model_to_file,
    scan_model_paths,
)
from local_sdk.orchestrator import OrchestrationEvent
from local_sdk.tools import stream_tool_loop

__all__ = ["DashboardHandler", "serve", "_open_preferred_browser"]

#: Environment variable overriding the saved-checkpoint directory scanned by
#: ``GET /api/checkpoints`` (defaults to ``.checkpoints`` under the cwd).
_CHECKPOINT_DIR_ENV = "LOCAL_SDK_CHECKPOINT_DIR"

#: Default saved-checkpoint directory, relative to the working directory.
_DEFAULT_CHECKPOINT_DIR = ".checkpoints"

#: Per-run cancellation flags keyed by ``X-Run-Id``; ``POST /api/cancel`` sets
#: them so the in-flight SSE generator stops cooperatively at its next event.
_ACTIVE_RUNS: Dict[str, threading.Event] = {}

#: System prompt used by the "agent" runner mode.
_AGENT_SYSTEM = (
    "You are a concise workspace agent. Prefer repo_map, read_symbol, "
    "search_text, git_inspect, and run_verify, and answer clearly."
)

#: System prompt used by the "orchestrate" runner mode.
_ORCHESTRATE_SYSTEM = (
    "You are a planning model. Reply with JSON only, no prose. "
    'Shape: {"steps": [{"step_id": 1, "worker": "...", "instruction": "...", '
    '"depends_on": []}]}. '
    "Reference only the worker names listed below."
)


def _collect_telemetry() -> Dict[str, Any]:
    """Collect live GPU, VRAM, and system RAM telemetry using stdlib + nvidia-smi."""
    import ctypes
    import subprocess as _sp

    gpu: Dict[str, Any] = {
        "available": False,
        "name": "",
        "util_pct": 0.0,
        "vram_used_mib": 0,
        "vram_total_mib": 0,
        "vram_pct": 0.0,
        "temp_c": 0,
        "power_w": 0.0,
    }
    try:
        out = _sp.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ],
            stderr=_sp.DEVNULL,
            text=True,
            timeout=2,
            creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0),
        )
        rows = [r.strip() for r in out.splitlines() if r.strip()]
        if rows:
            parts = [p.strip() for p in rows[0].split(",")]
            used = sum(int(float(r.split(",")[2])) for r in rows)
            total = sum(int(float(r.split(",")[3])) for r in rows)
            util = max(float(r.split(",")[1]) for r in rows)
            gpu.update(
                {
                    "available": True,
                    "name": parts[0],
                    "util_pct": round(util, 1),
                    "vram_used_mib": used,
                    "vram_total_mib": total,
                    "vram_pct": round((used / total * 100.0) if total else 0.0, 1),
                    "temp_c": int(float(parts[4])) if len(parts) > 4 else 0,
                    "power_w": round(float(parts[5]), 1) if len(parts) > 5 else 0.0,
                }
            )
    except Exception:
        pass

    ram_total_gb = 0.0
    ram_used_gb = 0.0
    if os.name == "nt":

        class _MEM(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = _MEM()
        st.dwLength = ctypes.sizeof(_MEM)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            ram_total_gb = round(st.ullTotalPhys / (1024**3), 1)
            ram_used_gb = round((st.ullTotalPhys - st.ullAvailPhys) / (1024**3), 1)
    ram_pct = round((ram_used_gb / ram_total_gb * 100.0) if ram_total_gb else 0.0, 1)
    import re as _re

    llama_stats: Dict[str, Any] = {
        "active_model": "",
        "tokens_per_sec": 0.0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "latency_ms": 0.0,
        "recent_logs": [],
    }
    try:
        with urllib.request.urlopen(
            f"{os.environ.get('LOCAL_SDK_BASE_URL', 'http://127.0.0.1:8080').rstrip('/').removesuffix('/v1')}/running",
            timeout=1.5,
        ) as r:
            running = json.loads(r.read().decode("utf-8", errors="replace")).get("running", [])
            if running:
                llama_stats["active_model"] = str(running[0].get("model", ""))
    except Exception:
        pass
    try:
        with urllib.request.urlopen(
            f"{os.environ.get('LOCAL_SDK_BASE_URL', 'http://127.0.0.1:8080').rstrip('/').removesuffix('/v1')}/logs",
            timeout=1.5,
        ) as r:
            lines = r.read().decode("utf-8", errors="replace").splitlines()[-120:]
        re_prompt = _re.compile(r"prompt eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens")
        re_eval = _re.compile(
            r"(?<!prompt )eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*runs.*?"
            r"([\d.]+)\s*tokens per second"
        )
        p_ms = 0.0
        e_ms = 0.0
        filtered = [
            ln
            for ln in lines
            if ln.strip() and "periodic check" not in ln and "running monitors" not in ln
        ]
        llama_stats["recent_logs"] = filtered[-12:]
        for ln in lines:
            if m := re_prompt.search(ln):
                p_ms = float(m.group(1))
                llama_stats["prompt_tokens"] = int(m.group(2))
            if m := re_eval.search(ln):
                e_ms = float(m.group(1))
                llama_stats["completion_tokens"] = int(m.group(2))
                llama_stats["tokens_per_sec"] = round(float(m.group(3)), 1)
        llama_stats["total_tokens"] = (
            llama_stats["prompt_tokens"] + llama_stats["completion_tokens"]
        )
        llama_stats["latency_ms"] = round(p_ms + e_ms, 1)
    except Exception:
        pass
    return {
        "gpu": gpu,
        "ram": {"used_gb": ram_used_gb, "total_gb": ram_total_gb, "pct": ram_pct},
        "inference": llama_stats,
    }



def _spec_to_dict(spec) -> Dict[str, Any]:
    """Serialize a :class:`~local_sdk.models.ModelSpec` for JSON transport."""
    data = asdict(spec)
    data["aliases"] = list(spec.aliases)
    data["tags"] = list(spec.tags)
    data["user_defined"] = spec.name in _USER_MODELS
    return data


def _safe_call(fn: Callable[[], Any]) -> Tuple[Any, Optional[str]]:
    """Run *fn*, returning ``(value, None)`` or ``(None, error_message)``."""
    try:
        return fn(), None
    except Exception as exc:  # noqa: BLE001 - surfaced to the browser
        return None, str(exc)


def _step_result_to_dict(result) -> Dict[str, Any]:
    """Serialize a :class:`~local_sdk.orchestrator.StepResult` for telemetry."""
    return {
        "step_id": result.step.step_id,
        "worker": result.step.worker,
        "model": result.model,
        "duration_ms": round(result.duration_ms, 1),
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "total_tokens": result.total_tokens,
        "tokens_per_sec": round(result.tokens_per_sec, 2),
        "tool_calls": len(result.tool_calls),
        "revisions": result.revisions,
        "output": result.output[:2000],
    }


def _orchestration_event_to_sse(event: OrchestrationEvent) -> Dict[str, Any]:
    """Map an :class:`OrchestrationEvent` onto the SSE event vocabulary."""
    if event.type == "plan_ready":
        return {
            "type": "plan_ready",
            "model": event.model,
            "plan": [
                {
                    "step_id": s.step_id,
                    "worker": s.worker,
                    "instruction": s.instruction,
                    "depends_on": s.depends_on,
                }
                for s in (event.plan or [])
            ],
        }
    if event.type == "step_start" and event.step is not None:
        return {
            "type": "step_start",
            "step_id": event.step.step_id,
            "worker": event.step.worker,
            "model": event.model,
            "instruction": event.step.instruction,
        }
    if event.type == "step_done" and event.step_result is not None:
        return {"type": "step_done", "telemetry": _step_result_to_dict(event.step_result)}
    if event.type == "checkpoint_saved":
        return {"type": "checkpoint_saved", "model": event.model}
    if event.type == "checkpoint_loaded":
        return {"type": "checkpoint_loaded", "model": event.model}
    if event.type == "step_revision":
        return {
            "type": "step_revision",
            "step_id": event.step.step_id if event.step else 0,
            "worker": event.step.worker if event.step else "",
            "attempt": event.attempt,
            "feedback": event.feedback,
        }
    if event.type == "step_retry":
        return {
            "type": "step_retry",
            "step_id": event.step.step_id if event.step else 0,
            "worker": event.step.worker if event.step else "",
            "attempt": event.attempt,
            "feedback": event.feedback,
        }
    if event.type == "final" and event.result is not None:
        result = event.result
        return {
            "type": "done",
            "answer": result.answer,
            "telemetry": {
                "steps": len(result.steps),
                "duration_ms": round(result.total_duration_ms, 1),
                "prompt_tokens": result.total_prompt_tokens,
                "completion_tokens": result.total_completion_tokens,
                "total_tokens": result.total_tokens,
                "tokens_per_sec": (
                    round(result.total_completion_tokens / (result.total_duration_ms / 1000), 2)
                    if result.total_duration_ms > 0
                    else 0.0
                ),
            },
        }
    return {"type": event.type, "model": event.model}


def _coerce_max_steps(payload: Dict[str, Any], default: int = 8) -> int:
    """Clamp ``payload["max_steps"]`` into the inclusive range ``1..50``."""
    try:
        steps = int(payload.get("max_steps", default))
    except (TypeError, ValueError):
        steps = default
    return max(1, min(50, steps))


def _coerce_max_tokens(payload: Dict[str, Any]) -> Optional[int]:
    """Clamp ``payload["max_tokens"]`` into ``64..65536`` (``None`` when unset)."""
    raw = payload.get("max_tokens")
    if raw in (None, "", 0):
        return None
    try:
        tokens = int(raw)
    except (TypeError, ValueError):
        return None
    return max(64, min(65536, tokens))


def _agent_events(
    client: Client,
    payload: Dict[str, Any],
    cancel_event: Optional[threading.Event] = None,
) -> Iterator[Dict[str, Any]]:
    """Stream one workspace-agent run as SSE-shaped event dicts.

    When *cancel_event* is set the generator stops consuming the tool loop at
    its next event and yields a final ``cancelled`` event. An optional
    ``max_tokens`` payload entry caps cumulative streamed output (estimated as
    ``len(delta) // 4`` tokens); exceeding it stops the run cleanly with an
    ``error`` event explaining the token budget cap was reached.
    """
    prompt = str(payload.get("prompt", "")).strip()
    if not prompt:
        raise ValueError("prompt must not be empty")
    model = str(payload.get("model") or "qwen4")
    allow_edit = bool(payload.get("edit"))
    max_steps = _coerce_max_steps(payload, default=8)
    max_tokens = _coerce_max_tokens(payload)
    extra: Dict[str, Any] = {}
    if max_tokens is not None:
        extra["max_tokens"] = max_tokens
    from local_sdk.agent import build_workspace_registry

    registry = build_workspace_registry(allow_edit=allow_edit)
    t0 = time.perf_counter()
    yield {
        "type": "step_start",
        "step_id": 1,
        "worker": "agent",
        "model": model,
        "instruction": prompt,
    }
    final = None
    cancelled = False
    raw_hist = payload.get("history")
    hist_blocks: List[str] = []
    if isinstance(raw_hist, list):
        for item in raw_hist[-12:]:
            if isinstance(item, dict):
                u_txt = str(item.get("user") or "").strip()
                a_txt = str(item.get("assistant") or "").strip()
                if u_txt or a_txt:
                    hist_blocks.append(f"User: {u_txt}\nAssistant: {a_txt[:1500]}")
    effective_prompt = (
        "Recent conversation:\n" + "\n---\n".join(hist_blocks) + f"\n\nTask: {prompt}"
        if hist_blocks
        else prompt
    )

    budget_exceeded = False
    streamed_tokens = 0
    for event in stream_tool_loop(
        client,
        effective_prompt,
        registry,
        model=model,
        system=_AGENT_SYSTEM,
        max_steps=max_steps,
        **extra,
    ):
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        if event.type == "content":
            yield {"type": "content", "delta": event.delta}
            streamed_tokens += len(event.delta) // 4
        elif event.type == "reasoning":
            yield {"type": "reasoning", "delta": event.delta}
            streamed_tokens += len(event.delta) // 4
        elif event.type == "tool_call" and event.call:
            fn = event.call.get("function") or {}
            yield {
                "type": "tool_call",
                "name": fn.get("name", ""),
                "arguments": fn.get("arguments", ""),
            }
        elif event.type == "tool_result":
            fn = (event.call or {}).get("function") or {}
            yield {"type": "tool_result", "name": fn.get("name", ""), "output": event.output}
        elif event.type == "done":
            final = event.result
        if max_tokens is not None and streamed_tokens > max_tokens:
            budget_exceeded = True
            break
    elapsed_ms = (time.perf_counter() - t0) * 1000
    if cancelled:
        yield {
            "type": "cancelled",
            "telemetry": {
                "steps": 1,
                "duration_ms": round(elapsed_ms, 1),
            },
        }
        return
    if budget_exceeded:
        yield {
            "type": "error",
            "message": (
                f"token budget cap reached: streamed ~{streamed_tokens} tokens "
                f"exceeds max_tokens={max_tokens}"
            ),
        }
        return
    if final is not None:
        yield {
            "type": "done",
            "answer": final.content,
            "telemetry": {
                "steps": final.steps,
                "duration_ms": round(elapsed_ms, 1),
                "tool_calls": len(final.calls),
            },
        }


def _orchestrate_events(
    client: Client,
    payload: Dict[str, Any],
    cancel_event: Optional[threading.Event] = None,
) -> Iterator[Dict[str, Any]]:
    """Stream one planner/worker orchestration run as SSE-shaped event dicts.

    A ``checkpoint_path`` (or ``checkpoint``) payload entry plus ``resume``
    resumes the orchestrator from a saved checkpoint; when *cancel_event* is
    set the stream stops draining queued events and yields a final
    ``cancelled`` event.
    """
    goal = str(payload.get("prompt", "")).strip()
    if not goal:
        raise ValueError("prompt must not be empty")
    model = str(payload.get("model") or "") or None
    allow_edit = bool(payload.get("edit"))
    checkpoint = (
        str(payload.get("checkpoint_path") or payload.get("checkpoint") or "").strip() or None
    )
    resume = bool(payload.get("resume"))
    max_steps = _coerce_max_steps(payload, default=8)
    max_tokens = _coerce_max_tokens(payload)

    from local_sdk.__main__ import _build_orchestrator

    args_namespace = type(
        "Args", (), {"edit": allow_edit, "worker_model": model, "planner_model": model}
    )()
    orch = _build_orchestrator(client, args_namespace)
    # Forward budget kwargs only when the orchestrator accepts them, so runs
    # keep working with orchestrators that don't support per-run limits.
    import inspect

    try:
        run_params = inspect.signature(orch.run).parameters
    except (TypeError, ValueError):  # pragma: no cover - defensive
        run_params = {}
    worker_kwargs: Dict[str, Any] = {}
    if "max_steps" in run_params:
        worker_kwargs["max_steps"] = max_steps
    if max_tokens is not None and "max_tokens" in run_params:
        worker_kwargs["max_tokens"] = max_tokens
    queue: List[Dict[str, Any]] = []
    done = threading.Event()

    def on_event(event: OrchestrationEvent) -> None:
        queue.append(_orchestration_event_to_sse(event))

    def worker() -> None:
        try:
            if resume and checkpoint:
                orch.resume(checkpoint, on_event=on_event, **worker_kwargs)
            else:
                orch.run(goal, on_event=on_event, checkpoint_path=checkpoint, **worker_kwargs)
        except Exception as exc:  # noqa: BLE001 - surfaced as an SSE error event
            queue.append({"type": "error", "message": str(exc)})
        finally:
            done.set()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    cursor = 0
    while True:
        while cursor < len(queue):
            yield queue[cursor]
            cursor += 1
        if done.wait(0.05):
            while cursor < len(queue):
                yield queue[cursor]
                cursor += 1
            return
        if cancel_event is not None and cancel_event.is_set():
            yield {"type": "cancelled", "message": "run cancelled by user"}
            return


def _ensure_registered_model(name: Any) -> None:
    m = str(name or "").strip()
    if not m:
        return
    try:
        get_model(m)
    except UnknownModel:
        register_model(ModelSpec(name=m, reasoning="think" in m.lower(), tags=("chat",)))


def run_stream_events(
    client: Client,
    payload: Dict[str, Any],
    cancel_event: Optional[threading.Event] = None,
) -> Iterator[Dict[str, Any]]:
    """Yield SSE event dicts for a runner payload (``agent`` or ``orchestrate``)."""
    for key in ("model", "planner_model", "worker_model"):
        _ensure_registered_model(payload.get(key))
    mode = str(payload.get("mode") or "agent")
    if mode == "orchestrate":
        yield from _orchestrate_events(client, payload, cancel_event=cancel_event)
    else:
        yield from _agent_events(client, payload, cancel_event=cancel_event)


def _default_checkpoint_dir() -> Path:
    """Resolve the saved-checkpoint directory from the environment or cwd."""
    override = os.environ.get(_CHECKPOINT_DIR_ENV, "").strip()
    return Path(override) if override else Path(_DEFAULT_CHECKPOINT_DIR)


#: Maximum length of a completed-step output preview in checkpoint listings.
_OUTPUT_PREVIEW_LIMIT = 160

#: Maximum number of shared blackboard entries returned per checkpoint.
_BOARD_PREVIEW_LIMIT = 24

#: Maximum length of any single rendered blackboard value.
_BOARD_VALUE_LIMIT = 120


def _preview_board(board: Any) -> Dict[str, Any]:
    """Return a display-safe, truncated view of a shared blackboard mapping."""
    if not isinstance(board, dict):
        return {}
    preview: Dict[str, Any] = {}
    for key, value in list(board.items())[:_BOARD_PREVIEW_LIMIT]:
        if isinstance(value, str):
            text = value if len(value) <= _BOARD_VALUE_LIMIT else value[:_BOARD_VALUE_LIMIT] + "…"
        elif isinstance(value, (int, float, bool)) or value is None:
            text = value
        else:
            rendered = repr(value)
            text = (
                rendered
                if len(rendered) <= _BOARD_VALUE_LIMIT
                else rendered[:_BOARD_VALUE_LIMIT] + "…"
            )
        preview[str(key)] = text
    return preview


def _completed_step_summaries(completed: Any) -> List[Dict[str, Any]]:
    """Summarise the ``completed`` section of a checkpoint payload for display."""
    summaries: List[Dict[str, Any]] = []
    if not isinstance(completed, list):
        return summaries
    for entry in completed:
        if not isinstance(entry, dict):
            continue
        result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
        step = result.get("step") if isinstance(result.get("step"), dict) else {}
        step_id = entry.get("step_id", step.get("step_id"))
        output = str(result.get("output") or "")
        summaries.append(
            {
                "id": step_id,
                "worker": str(step.get("worker") or ""),
                "task": str(step.get("instruction") or ""),
                "status": "done",
                "output_preview": (
                    output
                    if len(output) <= _OUTPUT_PREVIEW_LIMIT
                    else output[:_OUTPUT_PREVIEW_LIMIT] + "…"
                ),
            }
        )
    return summaries


def list_checkpoints(checkpoint_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """List saved checkpoints in *checkpoint_dir*, newest first.

    Each entry reports the checkpoint file name, its absolute path, the saved
    goal, a truncated ``completed_steps`` summary list (id/worker/task/
    status/output preview per step), a safely truncated view of the shared
    blackboard ``state``, and the file modification time.
    Corrupt or unreadable files are skipped rather than raising.
    """
    directory = Path(checkpoint_dir) if checkpoint_dir is not None else _default_checkpoint_dir()
    results: List[Dict[str, Any]] = []
    if not directory.is_dir():
        return results
    for path in sorted(directory.glob("*.json")):
        entry: Dict[str, Any] = {
            "name": path.name,
            "path": str(path.resolve()),
            "goal": "",
            "completed_steps": [],
            "state": {},
            "modified": path.stat().st_mtime,
        }
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        entry["goal"] = str(payload.get("goal") or "")
        completed = payload.get("completed")
        summaries = _completed_step_summaries(completed)
        entry["completed_steps"] = summaries
        entry["state"] = _preview_board(payload.get("board"))
        results.append(entry)
    results.sort(key=lambda item: item["modified"], reverse=True)
    return results


class ContextSessionStore:
    """Zero-dependency context session store for 'Personal' and 'Work' scopes.

    Persists to ``.local_sdk_sessions.json`` with separate entries for each scope.
    Each entry tracks:
      - total_runs: count of completed runs
      - avg_tokens_per_sec: rolling average across all runs
      - active_model: the model used in the most recent run
      - recent_tasks: last 10 task titles/inputs

    This uses only stdlib (json, threading, pathlib) with no external deps.
    """

    def __init__(self, index_path: Optional[Path] = None):
        if index_path is None:
            if os.environ.get("PYTEST_VERSION"):
                import tempfile

                index_path = Path(tempfile.mkdtemp()) / ".local_sdk_sessions.json"
            else:
                index_path = Path(".local_sdk_sessions.json")
        self._index_path = index_path
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        if not self._index_path.exists():
            return
        try:
            content = self._index_path.read_text(encoding="utf-8").strip()
            if content:
                self._data = json.loads(content)
        except (OSError, ValueError, TypeError):
            self._data = {}

    def _save(self) -> None:
        try:
            self._index_path.write_text(
                json.dumps(self._data, default=str, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass  # non-fatal; ignore disk errors

    def _ensure_scopes(self) -> None:
        for scope in ("Personal", "Work"):
            if scope not in self._data:
                self._data[scope] = {
                    "total_runs": 0,
                    "avg_tokens_per_sec": 0.0,
                    "active_model": "",
                    "recent_tasks": [],
                }

    def get_scopes(self) -> List[str]:
        """Return list of active scopes (Personal, Work)."""
        return list(self._data.keys())

    def get_scope(self, scope: str) -> Optional[Dict[str, Any]]:
        """Get the session data for a scope, creating it if missing."""
        self._ensure_scopes()
        return self._data.get(scope)

    def record_run(self, scope: str, result: Any) -> None:
        """Record a completed run into the active scope.

        *result* is a dict with keys like ``steps``, ``total_duration_ms``,
        ``total_tokens``, ``total_prompt_tokens``, ``total_completion_tokens``,
        and ``model``.

        Updates the scope's total_runs, avg_tokens_per_sec, active_model,
        and appends the task title to recent_tasks (keeps last 10).
        """
        self._ensure_scopes()
        data = self._data.get(scope, {})

        # Extract task title from result (use prompt/goal as fallback)
        task_title = str(result.get("prompt") or result.get("goal") or "unnamed")[:100]

        telemetry = result.get("telemetry", {})
        new_total_tokens = telemetry.get("total_tokens", 0)
        new_duration_ms = telemetry.get("duration_ms", 0)

        # Update counters
        prev_total_runs = data.get("total_runs", 0)
        prev_avg = data.get("avg_tokens_per_sec", 0.0)
        new_total_runs = prev_total_runs + 1
        avg_calc = (
            prev_avg * prev_total_runs + new_total_tokens / (new_duration_ms / 1000.0)
            if new_duration_ms
            else 0.0
        )
        new_avg = round(avg_calc / new_total_runs, 2)

        # Track active model
        model = result.get("model", "")
        if model:
            data["active_model"] = model

        # Update recent tasks (keep last 10)
        recent = data.get("recent_tasks", [])
        recent = [task_title] + recent[:9]
        data["recent_tasks"] = recent

        data["total_runs"] = new_total_runs
        data["avg_tokens_per_sec"] = new_avg

        self._data[scope] = data
        self._save()

    def clear_scope(self, scope: str) -> None:
        """Clear context history for a scope, resetting to defaults."""
        self._ensure_scopes()
        self._data[scope] = {
            "total_runs": 0,
            "avg_tokens_per_sec": 0.0,
            "active_model": "",
            "recent_tasks": [],
        }
        self._save()

    def get_all(self) -> Dict[str, Any]:
        """Return all scopes' session data."""
        self._ensure_scopes()
        return dict(self._data)


#: Global context store instance (initialized at module load time).
_CONTEXT_STORE = ContextSessionStore()


class DashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler exposing the dashboard page and its JSON/SSE API."""

    server_version = "LocalSDKUI/0.6"

    def __init__(
        self,
        *args,
        client: Optional[Client] = None,
        models_dir: Optional[Path] = None,
        checkpoint_dir: Optional[Path] = None,
        **kwargs,
    ) -> None:
        self.client = client if client is not None else Client()
        self.models_dir = Path(models_dir) if models_dir is not None else default_models_file()
        self.checkpoint_dir = (
            Path(checkpoint_dir) if checkpoint_dir is not None else _default_checkpoint_dir()
        )
        super().__init__(*args, **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - stdlib signature
        """Keep test output quiet; the browser is the only audience."""

    # -- verbs ----------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - stdlib signature
        path = self.path.split("?", 1)[0]
        if path == "/":
            self._send_html(INDEX_HTML)
        elif path == "/api/models":
            self._send_json({"models": [_spec_to_dict(s) for s in list_models()]})
        elif path == "/api/health":
            health, err = _safe_call(self.client.health)
            live, live_err = _safe_call(self.client.list_models)
            self._send_json(
                {
                    "base_url": self.client.base_url,
                    "ok": bool(health),
                    "error": err,
                    "live_models": live or [],
                    "live_error": live_err,
                }
            )
        elif path == "/api/telemetry":
            self._send_json(_collect_telemetry())
        elif path == "/api/apps":
            tdir = Path(__file__).resolve().parents[1] / "tools"
            apps = []
            for d in sorted(tdir.glob("*_ext")):
                slug = d.name[:-4]
                mf = d / "manifest.json"
                meta = json.loads(mf.read_text(encoding="utf-8-sig")) if mf.is_file() else {}
                host_hdr = self.headers.get('Host') or f'127.0.0.1:{self.server.server_address[1]}'
                u_open = (
                    f'http://{host_hdr}'
                    f"/{slug}"
                    if slug in ("deals", "deal-scraper")
                    else f"file:///{(tdir.parent / (slug + '.html')).as_posix()}"
                )
                apps.append(
                    {
                        "slug": slug,
                        "name": meta.get("name", slug.title()),
                        "open_url": u_open,
                        "refresh_url": f"{slug}://refresh",
                    }
                )
            self._send_json({"apps": apps})
        elif path in ("/deals", "/deal-scraper"):
            f = Path(__file__).resolve().parents[1] / "tools/dashboards/deal_scraper_live.html"
            data = f.read_bytes() if f.is_file() else b"<h1>Run Get-DealScraper.ps1 first</h1>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path == "/api/voices":
            from local_sdk.voice import list_voices

            self._send_json({"voices": sorted(list_voices().keys())})
        elif path == "/api/voice/audio":
            self._handle_voice_audio()
        elif path == "/api/stage":
            self._handle_stage_get()
        elif path == "/api/checkpoints":
            self._send_json(
                {
                    "checkpoint_dir": str(self.checkpoint_dir),
                    "checkpoints": list_checkpoints(self.checkpoint_dir),
                }
            )
        elif path == "/api/context":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            scope = query.get("scope", ["Personal"])[0]  # default to Personal
            self._send_json(
                {
                    "ok": True,
                    "scope": scope,
                    "data": _CONTEXT_STORE.get_scope(scope),
                }
            )
        else:
            self._send_json({"error": "not found"}, status=404)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802 - stdlib signature
        path = self.path.split("?", 1)[0]
        if path == "/api/context":
            self._handle_context()
        elif path == "/api/scan":
            self._handle_scan()
        elif path == "/api/discover":
            self._handle_discover()
        elif path == "/api/media/probe":
            self._handle_media_probe()
        elif path == "/api/media/ingest":
            self._handle_media_ingest()
        elif path == "/api/media/search":
            self._handle_media_search()
        elif path == "/api/run":
            self._handle_run()
        elif path == "/api/cancel":
            self._handle_cancel()
        elif path == "/api/critique":
            self._handle_critique()
        elif path == "/api/deals/refresh":
            import subprocess

            global _DEAL_SCRAPER_PROC
            proc = globals().get("_DEAL_SCRAPER_PROC")
            if proc is not None and proc.poll() is None:
                _DEAL_SCRAPER_PROC.terminate()
            ps = Path(__file__).resolve().parents[2] / "deal-scraper/scripts/Get-DealScraper.ps1"
            if not ps.is_file():
                ps = Path(__file__).resolve().parents[1] / "tools/Get-DealScraper.ps1"
            _DEAL_SCRAPER_PROC = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-WindowStyle",
                    "Hidden",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps),
                ],
            )
            self._send_json({"ok": True})
        elif path == "/api/voice":
            self._handle_voice()
        elif path == "/api/stage":
            self._handle_stage_post()
        elif path == "/api/restart-agents":
            self._handle_restart_agents()
        else:
            self._send_json({"error": "not found"}, status=404)

    # -- endpoints ------------------------------------------------------

    def _handle_restart_agents(self) -> None:
        """Stop existing HUD processes and relaunch Engine-Monitor (:8091) + Aider-Agent (:8092)."""
        import os
        import subprocess
        import sys
        import threading
        import time

        if os.name != "nt":
            self._send_json({"ok": False, "error": "Windows required"}, status=400)
            return

        ui_pid = os.getpid()
        root = str(Path(__file__).resolve().parent.parent)
        msg = "Restarting Aider-Agent (:8092) & Engine-Monitor (:8091)"
        self._send_json({"ok": True, "message": msg})

        def _worker() -> None:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            kill_cmd = (
                f"Get-CimInstance Win32_Process -EA 0 | "
                f"Where-Object {{ $_.ProcessId -ne {ui_pid} -and "
                r"$_.CommandLine -notmatch 'local_sdk\s+ui' -and "
                "($_.Name -eq 'aider.exe' -or "
                "($_.Name -eq 'brave.exe' -and "
                "$_.CommandLine -match 'brave-hud-(monitor|agent)') -or "
                "($_.Name -like 'python*' -and "
                r"$_.CommandLine -match '(engine_monitor\.py|local_sdk\s+agent\s+--gui)')) } | "
                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA 0 }"
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", kill_cmd],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.35)
            mon_py = os.path.join(root, "tools", "engine_monitor.py")
            if os.path.exists(mon_py):
                subprocess.Popen(
                    [sys.executable, mon_py, "--port", "8091"],
                    cwd=root,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                )
            time.sleep(0.25)
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "local_sdk",
                    "agent",
                    "--gui",
                    "-m",
                    "qwen3.5-9b",
                    "--port",
                    "8092",
                ],
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_media_probe(self) -> None:
        from local_sdk.media import probe_media

        body = self._read_json()
        source = str(body.get("source") or "").strip()
        if not source:
            self._send_json({"error": "source is required"}, status=400)
            return
        try:
            self._send_json({"ok": True, "meta": probe_media(source)})
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)

    def _handle_media_ingest(self) -> None:
        from local_sdk.media import index_media

        body = self._read_json()
        source = str(body.get("source") or "").strip()
        if not source:
            self._send_json({"error": "source is required"}, status=400)
            return
        try:
            res = index_media(
                source,
                index_path=str(body.get("index_path") or ".local_sdk_media/index.json"),
                interval_sec=float(body.get("interval") or 5.0),
                max_frames=int(body.get("max_frames") or 6),
                summary_model=str(
                    body.get("summary_model") or "Qwen3.5-9B-Uncensored-HauhauCS-Aggressive-Q4_K_M"
                ),
                embed_model=str(body.get("embed_model") or "nomic-embed-text-v1.5.Q8_0"),
                client=self.client,
            )
            self._send_json({"ok": True, "result": asdict(res)})
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)

    def _handle_media_search(self) -> None:
        from local_sdk.index import LocalIndex

        body = self._read_json()
        query = str(body.get("query") or "").strip()
        idx_file = Path(str(body.get("index_path") or ".local_sdk_media/index.json"))
        if not query:
            self._send_json({"error": "query is required"}, status=400)
            return
        if not idx_file.exists():
            self._send_json(
                {"error": f"index not found: {idx_file} (click Ingest first)"}, status=400
            )
            return
        try:
            idx = LocalIndex.load(idx_file, client=self.client)
            hits = idx.search(query, top_k=int(body.get("top_k") or 5))
            self._send_json(
                {
                    "ok": True,
                    "hits": [
                        {
                            "score": round(h.score, 4),
                            "line": h.chunk.start_line,
                            "text": h.chunk.text,
                        }
                        for h in hits
                    ],
                }
            )
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)

    def _handle_critique(self) -> None:
        import importlib.util
        from pathlib import Path

        body = self._read_json()
        url = str(body.get("url") or "").strip()
        if not url:
            self._send_json({"error": "url is required"}, status=400)
            return
        focus = str(body.get("focus") or "")
        viewport = str(body.get("viewport") or "both").lower()
        model = str(body.get("model") or "gemma4")
        if viewport not in ("both", "desktop", "mobile"):
            self._send_json(
                {"error": "viewport must be in ('both','desktop','mobile')"}, status=400
            )
            return
        tools_path = Path(__file__).resolve().parent.parent / "tools" / "visual_critique.py"
        spec = importlib.util.spec_from_file_location("visual_critique", tools_path)
        if spec is None or spec.loader is None:
            self._send_json({"error": f"failed to load: {tools_path}"}, status=400)
            return
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        try:
            vps = ("desktop", "mobile") if viewport == "both" else (viewport,)
            prompt = (
                f"{mod.DEFAULT_CRITIQUE_PROMPT} Focus: {focus}"
                if focus
                else mod.DEFAULT_CRITIQUE_PROMPT
            )
            res = mod.critique_ui(
                url, prompt=prompt, model=model, viewports=vps, client=self.client
            )
            from dataclasses import asdict

            self._send_json({"ok": True, "result": asdict(res)})
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)

    def _handle_voice(self) -> None:
        from dataclasses import asdict
        from urllib.parse import quote

        from local_sdk.voice import synthesize_speech

        body = self._read_json()
        text = str(body.get("text") or "").strip()
        if not text:
            self._send_json({"error": "text is required"}, status=400)
            return
        voice = str(body.get("voice") or "pikachu").strip() or "pikachu"
        play = bool(body.get("play", False))
        try:
            res = synthesize_speech(text, voice=voice, play=play)
            audio_url = f"/api/voice/audio?path={quote(res.output_wav)}"
            self._send_json({"ok": True, "result": asdict(res), "audio_url": audio_url})
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=400)

    def _handle_voice_audio(self) -> None:
        import tempfile
        from urllib.parse import parse_qs, urlparse

        qs = parse_qs(urlparse(self.path).query)
        raw = (qs.get("path") or [""])[0]
        if not raw:
            self._send_json({"error": "path is required"}, status=400)
            return
        target = Path(raw).resolve()
        tmp_root = Path(tempfile.gettempdir()).resolve()
        vc_root = (Path(__file__).resolve().parents[1] / "tools/dashboards/voice_cache").resolve()
        in_allowed = tmp_root in target.parents or vc_root in target.parents
        if target.suffix.lower() != ".wav" or not target.is_file() or not in_allowed:
            self._send_json({"error": "invalid audio path"}, status=400)
            return
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _stage_dir(self) -> Path:
        root = Path(__file__).resolve().parent.parent / "_staging"
        root.mkdir(parents=True, exist_ok=True)
        (root / "history").mkdir(parents=True, exist_ok=True)
        return root

    def _handle_stage_get(self) -> None:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        raw_name = query.get("name", ["latest.txt"])[0]
        name = Path(raw_name).name or "latest.txt"
        target = self._stage_dir() / name
        content = target.read_text(encoding="utf-8") if target.exists() else ""
        raw_len = len(content.encode("utf-8"))
        self._send_json({"ok": True, "name": name, "content": content, "bytes": raw_len})

    def _handle_stage_post(self) -> None:
        import datetime

        body = self._read_json()
        if body is None:
            return
        name = Path(str(body.get("name") or "latest.txt")).name or "latest.txt"
        content = str(body.get("content") or "")
        stage = self._stage_dir()
        (stage / name).write_text(content, encoding="utf-8")
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        (stage / "history" / f"{ts}_{name}").write_text(content, encoding="utf-8")
        self._send_json({"ok": True, "name": name, "bytes": len(content.encode("utf-8"))})

    def _handle_context(self) -> None:
        """Handle POST /api/context to record or clear context history.

        Payload format:
          - scope: "Personal" or "Work" (required)
          - action: "clear" to clear history, or "record" (default) to record a run
          - context: (optional for "record") task title/prompt to associate with run

        For "record" action, the payload *may* also contain a "context" field
        which is used to update the active scope's task history.
        """
        body = self._read_json()
        if body is None:
            return

        scope = str(body.get("scope") or "").strip()
        if not scope:
            self._send_json({"error": "scope is required"}, status=400)
            return

        if scope not in ("Personal", "Work"):
            self._send_json(
                {"error": f"scope must be 'Personal' or 'Work', got: {scope}"}, status=400
            )
            return

        action = str(body.get("action") or "record")

        if action == "clear":
            _CONTEXT_STORE.clear_scope(scope)
            self._send_json({"ok": True, "scope": scope, "action": "cleared"})
            return

        # For "record" action, extract context from payload (if provided)
        # This is used to update the active scope's task history
        context = str(body.get("context") or "").strip()
        if context:
            # Update the scope's active task title
            data = _CONTEXT_STORE.get_scope(scope)
            if data:
                data["active_model"] = context[:100]
                _CONTEXT_STORE._save()

        self._send_json({"ok": True, "scope": scope, "action": action})

    def _handle_scan(self) -> None:
        found = scan_model_paths([str(p) for p in auto_model_roots()])
        saved = [str(save_model_to_file(spec, self.models_dir)) for spec in found]
        self._send_json(
            {
                "scanned": [_spec_to_dict(s) for s in found],
                "saved": saved,
                "models": [_spec_to_dict(s) for s in list_models()],
            }
        )

    def _handle_discover(self) -> None:
        try:
            found = discover_models(self.client.base_url, timeout=5.0)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
            self._send_json({"error": f"discovery failed: {exc}"}, status=502)
            return
        saved = [str(save_model_to_file(spec, self.models_dir)) for spec in found]
        self._send_json(
            {
                "discovered": [_spec_to_dict(s) for s in found],
                "saved": saved,
                "models": [_spec_to_dict(s) for s in list_models()],
            }
        )

    def _handle_run(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        run_id = str(self.headers.get("X-Run-Id") or "").strip()
        cancel_event = threading.Event()
        if run_id:
            _ACTIVE_RUNS[run_id] = cancel_event

        # Extract optional "context" field from payload to determine the active scope
        scope = str(payload.get("context") or "Personal")
        if scope not in ("Personal", "Work"):
            scope = "Personal"  # default fallback

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            events = run_stream_events(self.client, payload, cancel_event=cancel_event)
            for event in events:
                self.wfile.write(_sse_frame(event).encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # noqa: BLE001 - surfaced as an SSE error event
            try:
                self.wfile.write(_sse_frame({"type": "error", "message": str(exc)}).encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
        finally:
            if run_id:
                _ACTIVE_RUNS.pop(run_id, None)

            # Log the completed run (or error) to the active scope
            # Build a result summary for logging
            result = {"model": "default", "telemetry": {"duration_ms": 0, "total_tokens": 0}}
            try:
                # Find the final event type
                for e in events:
                    t = e.get("type")
                    if t in ("done", "error", "cancelled"):
                        event_type = t
                        result["type"] = event_type
                        if event_type in ("done", "error"):
                            result["telemetry"] = e.get("telemetry", {})
                            result["answer"] = e.get("answer", "")
                            result["message"] = e.get("message", "")
                        break
            except Exception:
                pass

            # Record to the active scope if the run type is "done"
            if result["type"] == "done":
                try:
                    _CONTEXT_STORE.record_run(scope, result)
                except Exception:
                    pass  # Ignore logging errors

    def _handle_cancel(self) -> None:
        """Signal an in-flight run (by ``X-Run-Id``) to stop at its next event."""
        payload = self._read_json()
        if payload is None:
            return
        run_id = str(payload.get("run_id") or self.headers.get("X-Run-Id") or "").strip()
        event = _ACTIVE_RUNS.get(run_id) if run_id else None
        if event is None:
            self._send_json({"error": f"no active run: {run_id!r}"}, status=404)
            return
        event.set()
        self._send_json({"ok": True, "run_id": run_id})

    # -- helpers --------------------------------------------------------

    def _read_json(self) -> Optional[Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            return payload
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"error": f"invalid JSON body: {exc}"}, status=400)
            return None

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)


def _sse_frame(event: Dict[str, Any]) -> str:
    """Format one event dict as an SSE ``data:`` frame."""
    return f"data: {json.dumps(event, default=str)}\n\n"


def _open_preferred_browser(url: str) -> None:
    """Open the given URL in the preferred browser.

    Prefers Brave, Chrome, or Firefox (never Edge) across Windows, macOS, and Linux.
    Falls back to webbrowser.open() if no preferred browser is found or in headless mode.

    Priority order (platform-specific):
    - Windows: Brave > Chrome > Firefox > Edge (never first)
    - macOS: Brave > Chrome > Firefox
    - Linux: Brave > Chrome > Firefox

    Args:
        url: The URL to open in the browser.

    Returns:
        None
    """
    import os
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    if not url:
        return

    # Define browser paths by platform
    def get_windows_paths():
        """Windows paths to check in ProgramFiles, ProgramFiles(x86), LOCALAPPDATA."""
        pf = Path(os.environ.get("ProgramFiles", "C:\\Program Files"))
        pf_x86 = Path(os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)"))
        la = Path(os.environ.get("LOCALAPPDATA", Path(sys.prefix)))
        # Brave paths
        brave_paths = [
            pf / "BraveSoftware" / "Brave-Browser" / "brave.exe",
            pf_x86 / "BraveSoftware" / "Brave-Browser" / "brave.exe",
            la / "BraveSoftware" / "Brave-Browser" / "brave.exe",
        ]
        # Chrome paths
        chrome_paths = [
            pf / "Google" / "Chrome" / "Application" / "chrome.exe",
            pf_x86 / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        # Firefox paths
        firefox_paths = [
            pf / "Mozilla" / "Firefox" / "firefox.exe",
            pf_x86 / "Mozilla" / "Firefox" / "firefox.exe",
        ]
        return brave_paths, chrome_paths, firefox_paths

    def get_macos_paths():
        """macOS paths in /Applications."""
        app_path = Path("/Applications")
        return [
            app_path / "Brave Browser.app",
            app_path / "Google Chrome.app",
            app_path / "Firefox.app",
        ]

    def get_linux_paths():
        """Linux paths via shutil.which."""
        return [
            "brave-browser",
            "brave",
            "google-chrome",
            "chromium",
            "firefox",
        ]

    def check_windows_paths(brave_paths, chrome_paths, firefox_paths):
        """Check Windows paths in priority order, launch browser and return True/False."""
        all_paths = [*brave_paths, *chrome_paths, *firefox_paths]
        for path in all_paths:
            if path.exists():
                subprocess.Popen([str(path), url])
                return True
        return False

    def check_macos_paths(paths):
        """Check macOS paths in priority order, launch browser and return True/False."""
        for path in paths:
            if path.exists():
                subprocess.Popen(["open", "-a", str(path), url])
                return True
        return False

    def check_linux_paths(paths):
        """Check Linux paths in priority order, launch browser and return True/False."""
        for exe in paths:
            exe_path = shutil.which(exe)
            if exe_path:
                subprocess.Popen([exe_path, url])
                return True
        return False

    try:
        if sys.platform.startswith("win"):
            if not check_windows_paths(*get_windows_paths()):
                webbrowser.open(url)
        elif sys.platform == "darwin":
            if not check_macos_paths(get_macos_paths()):
                webbrowser.open(url)
        elif sys.platform.startswith("linux"):
            if not check_linux_paths(get_linux_paths()):
                webbrowser.open(url)

    except Exception:  # noqa: BLE001 - headless environments
        # Fall back to webbrowser if all checks fail
        webbrowser.open(url)


def serve(
    host: str = "127.0.0.1",
    port: int = 8090,
    *,
    client: Optional[Client] = None,
    models_dir: Optional[Path] = None,
    checkpoint_dir: Optional[Path] = None,
    open_browser: bool = True,
) -> ThreadingHTTPServer:
    """Start the dashboard server and return it (already serving in a thread)."""
    handler = lambda *args, **kwargs: DashboardHandler(  # noqa: E731 - factory closure
        *args, client=client, models_dir=models_dir, checkpoint_dir=checkpoint_dir, **kwargs
    )
    from local_sdk.ports import pick_port, register_port

    port = pick_port(port, host=host, env_var="LOCAL_SDK_DASHBOARD_PORT")
    register_port("dashboard", port)
    server = ThreadingHTTPServer((host, port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    if open_browser:
        try:
            _open_preferred_browser(f"http://{host}:{port}/")
        except Exception:  # noqa: BLE001 - headless environments
            pass
    return server


# ---------------------------------------------------------------------------
# Single-page dashboard (dark mode, zero external assets)
# ---------------------------------------------------------------------------

INDEX_HTML = (Path(__file__).with_name("dashboard.html")).read_text(encoding="utf-8")
