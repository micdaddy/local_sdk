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
    auto_model_roots,
    default_models_file,
    discover_models,
    list_models,
    save_model_to_file,
    scan_model_paths,
)
from local_sdk.orchestrator import OrchestrationEvent
from local_sdk.tools import stream_tool_loop

__all__ = ["DashboardHandler", "serve"]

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


def _spec_to_dict(spec) -> Dict[str, Any]:
    """Serialize a :class:`~local_sdk.models.ModelSpec` for JSON transport."""
    data = asdict(spec)
    data["aliases"] = list(spec.aliases)
    data["tags"] = list(spec.tags)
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
    """Clamp ``payload["max_tokens"]`` into ``64..32768`` (``None`` when unset)."""
    raw = payload.get("max_tokens")
    if raw in (None, "", 0):
        return None
    try:
        tokens = int(raw)
    except (TypeError, ValueError):
        return None
    return max(64, min(32768, tokens))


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
    budget_exceeded = False
    streamed_tokens = 0
    for event in stream_tool_loop(
        client, prompt, registry, model=model, system=_AGENT_SYSTEM, max_steps=max_steps, **extra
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


def run_stream_events(
    client: Client,
    payload: Dict[str, Any],
    cancel_event: Optional[threading.Event] = None,
) -> Iterator[Dict[str, Any]]:
    """Yield SSE event dicts for a runner payload (``agent`` or ``orchestrate``)."""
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
        elif path == "/api/checkpoints":
            self._send_json(
                {
                    "checkpoint_dir": str(self.checkpoint_dir),
                    "checkpoints": list_checkpoints(self.checkpoint_dir),
                }
            )
        else:
            self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:  # noqa: N802 - stdlib signature
        path = self.path.split("?", 1)[0]
        if path == "/api/scan":
            self._handle_scan()
        elif path == "/api/discover":
            self._handle_discover()
        elif path == "/api/run":
            self._handle_run()
        elif path == "/api/cancel":
            self._handle_cancel()
        else:
            self._send_json({"error": "not found"}, status=404)

    # -- endpoints ------------------------------------------------------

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
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for event in run_stream_events(self.client, payload, cancel_event=cancel_event):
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
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _sse_frame(event: Dict[str, Any]) -> str:
    """Format one event dict as an SSE ``data:`` frame."""
    return f"data: {json.dumps(event, default=str)}\n\n"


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
    server = ThreadingHTTPServer((host, port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    if open_browser:
        try:
            webbrowser.open(f"http://{host}:{port}/")
        except Exception:  # noqa: BLE001 - headless environments
            pass
    return server


# ---------------------------------------------------------------------------
# Single-page dashboard (dark mode, zero external assets)
# ---------------------------------------------------------------------------

INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta name="color-scheme" content="dark">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>local_sdk dashboard</title>
<style>
  :root, html, body {
    color-scheme: dark;
    background-color: #0d1117;
    color: #e6edf3;
  }
  select, select option, select optgroup,
  input, textarea {
    background-color: #161b22 !important;
    color: #e6edf3 !important;
    border-color: #30363d;
  }
  select option:checked,
  select option:hover {
    background-color: #1f6feb !important;
    color: #ffffff !important;
  }
  ::-webkit-scrollbar {
    width: 10px;
    height: 10px;
    background: #0d1117;
  }
  ::-webkit-scrollbar-thumb {
    background: #30363d;
    border-radius: 6px;
  }
  ::-webkit-scrollbar-thumb:hover {
    background: #484f58;
  }
:root{--bg:#0d1117;--panel:#161b22;--border:#30363d;--text:#c9d1d9;--dim:#8b949e;
--accent:#58a6ff;--green:#3fb950;--red:#f85149;--amber:#d29922;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 system-ui,sans-serif}
header{padding:14px 20px;border-bottom:1px solid var(--border);display:flex;
align-items:center;gap:12px;background:var(--panel)}
header h1{font-size:16px;margin:0;color:var(--accent)}
.badge{padding:2px 10px;border-radius:12px;font-size:12px;border:1px solid var(--border)}
.badge.ok{color:var(--green);border-color:var(--green)}
.badge.bad{color:var(--red);border-color:var(--red)}
main{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:16px;
max-width:1400px;margin:0 auto}
section{background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:14px}
section h2{margin:0 0 10px;font-size:13px;text-transform:uppercase;
letter-spacing:.08em;color:var(--dim)}
button{background:#21262d;color:var(--text);border:1px solid var(--border);border-radius:6px;
padding:6px 12px;cursor:pointer;font-size:13px}
button:hover{border-color:var(--accent)}
button:disabled{opacity:.5;cursor:default}
select,input[type=text]{background:#0d1117;color:var(--text);border:1px solid var(--border);
border-radius:6px;padding:6px 8px;font-size:13px;width:100%}
table{width:100%;border-collapse:collapse;font-size:12px;font-family:var(--mono)}
th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--border);white-space:nowrap}
th{color:var(--dim);font-weight:600}
.tag{display:inline-block;background:#21262d;border:1px solid var(--border);border-radius:10px;
padding:0 8px;margin:1px;font-size:11px;color:var(--dim)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));
gap:8px;margin-bottom:10px}
.stat{background:#0d1117;border:1px solid var(--border);border-radius:6px;
padding:8px;text-align:center}
.stat .v{font-size:18px;font-family:var(--mono);color:var(--accent)}
.stat .k{font-size:11px;color:var(--dim)}
#events,#out{background:#010409;border:1px solid var(--border);border-radius:6px;
font-family:var(--mono);font-size:12px;padding:8px;height:220px;overflow-y:auto;white-space:pre-wrap}
#events .t{color:var(--dim)}
#events .e-content{color:var(--text)}
#events .e-reasoning{color:var(--amber)}
#events .e-tool_call{color:var(--accent)}
#events .e-tool_result{color:var(--dim)}
.diff-card{background:#0d1117;border:1px solid var(--border);border-radius:6px;
padding:6px 8px;margin:4px 0;font-family:var(--mono);font-size:12px}
.diff-card .diff-name{color:var(--accent)}
.diff-card .diff-add{color:var(--green)}
.diff-card .diff-del{color:var(--red)}
.diff-card .diff-hunk{color:var(--dim)}
#events .e-error{color:var(--red)}
#events .e-step_start,#events .e-step_done{color:var(--green)}
#events .e-tool_result{color:var(--dim)}
.diffcard{background:#0d1117;border:1px solid var(--border);border-radius:6px;
 margin:4px 0;padding:6px 8px;font-family:var(--mono);font-size:12px;overflow-x:auto}
.diffcard .d-name{color:var(--accent);margin-bottom:4px}
.diffcard .d-add{color:var(--green)}
.diffcard .d-del{color:var(--red)}
.diffcard .d-hunk{color:var(--dim)}
.row{display:flex;gap:8px;margin-bottom:8px;align-items:center}
.row label{font-size:12px;color:var(--dim);white-space:nowrap}
textarea{width:100%;background:#0d1117;color:var(--text);border:1px solid var(--border);
border-radius:6px;padding:8px;font:13px var(--mono);min-height:70px;resize:vertical}
.switch{display:flex;border:1px solid var(--border);border-radius:6px;overflow:hidden}
.switch button{border:none;border-radius:0}
.switch button.on{background:var(--accent);color:#0d1117}
.wide{grid-column:1/-1}
.ckpt-inspector{background:#0d1117;border:1px solid var(--border);border-radius:6px;
 padding:8px;margin-bottom:8px;font-size:12px}
.ckpt-inspector h3{margin:0 0 6px;font-size:12px;color:var(--accent)}
.ckpt-inspector .ci-goal{color:var(--text);margin-bottom:6px;word-break:break-word}
.ckpt-inspector .ci-steps{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:6px}
.ckpt-inspector .ci-step{border:1px solid var(--border);border-radius:4px;padding:2px 6px;
 font-family:var(--mono);color:var(--dim)}
.ckpt-inspector .ci-step b{color:var(--green)}
.ckpt-inspector .ci-state{font-family:var(--mono);color:var(--dim);word-break:break-word}
</style>
</head>
<body>
<header>
  <h1>local_sdk</h1>
  <span class="badge" id="health">checking&hellip;</span>
  <span class="badge" id="baseurl"></span>
</header>
<main>
  <section>
    <h2>Model Catalog</h2>
    <div class="row">
      <button id="btn-scan">Scan disk</button>
      <button id="btn-discover">Discover live</button>
      <button id="btn-refresh">Refresh</button>
    </div>
    <table id="catalog"><thead><tr><th>name</th><th>tags</th>
    <th>reasoning</th><th>tools</th></tr></thead>
    <tbody></tbody></table>
  </section>
  <section>
    <h2>Runner</h2>
    <div class="row">
      <label>mode</label>
      <div class="switch" style="flex-shrink:0;white-space:nowrap">
        <button id="mode-agent" class="on">agent</button>
        <button id="mode-orchestrate">orchestrate</button>
      </div>
    </div>
    <div class="row">
      <label for="model">model</label>
      <select id="model" style="flex:1;min-width:0;width:100%;text-overflow:ellipsis"></select>
    </div>
    <div class="row">
      <label><input type="checkbox" id="edit"> --edit</label>
      <input type="text" id="checkpoint" placeholder="checkpoint path (optional)">
      <button id="btn-resume">Resume</button>
    </div>
    <div class="row">
      <label for="maxSteps">max steps</label>
      <input id="maxSteps" type="number" min="1" max="50" value="8" style="width:70px">
      <label for="maxTokens">tokens</label>
      <input id="maxTokens" type="number" min="64" max="32768" placeholder="Max tokens"
        style="width:110px">
    </div>
    <div class="row" id="ckpt-row" style="display:none">
      <label>saved</label><select id="checkpoints"><option value="">(none)</option></select>
      <button id="btn-refresh-ckpt" style="flex-shrink:0">Refresh</button>
    </div>
    <div id="ckpt-inspector" class="ckpt-inspector" style="display:none">
      <h3>Checkpoint Inspector</h3>
      <div class="ci-goal" id="ci-goal"></div>
      <div class="ci-steps" id="ci-steps"></div>
      <div class="ci-state" id="ci-state"></div>
    </div>
    <textarea id="prompt" placeholder="prompt or goal&hellip;"></textarea>
    <div class="row" style="margin-top:8px">
      <button id="btn-run">Run</button>
      <button id="btn-stop" disabled>Stop</button>
    </div>
  </section>
  <section class="wide">
    <h2>Live Telemetry &amp; Event Stream</h2>
    <div class="stats">
      <div class="stat"><div class="v" id="s-tps">0</div><div class="k">tokens/sec</div></div>
      <div class="stat"><div class="v" id="s-prompt">0</div><div class="k">prompt tokens</div></div>
      <div class="stat"><div class="v" id="s-completion">0</div>
      <div class="k">completion tokens</div></div>
      <div class="stat"><div class="v" id="s-total">0</div><div class="k">total tokens</div></div>
      <div class="stat"><div class="v" id="s-latency">0</div><div class="k">latency (ms)</div></div>
    </div>
    <table id="steps"><thead><tr><th>step</th><th>worker</th><th>model</th><th>ms</th>
    <th>tok/s</th><th>prompt</th><th>compl</th><th>total</th><th>tools</th></tr></thead>
    <tbody></tbody></table>
    <div id="events" style="margin-top:10px"></div>
  </section>
</main>
<script>
const $=id=>document.getElementById(id);
let mode="agent";
function log(type,text){
  const el=document.createElement("div");
  el.className="e-"+type;
  el.innerHTML='<span class="t">'+new Date().toLocaleTimeString()+"</span> "+
    text.replace(/&/g,"&amp;").replace(/</g,"&lt;");
  const box=$("events");box.appendChild(el);box.scrollTop=box.scrollHeight;
}
function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}
function isDiff(text){return /(^|\n)(--- |\x2b\x2b\x2b |@@ )/.test(String(text));}
function diffCard(name,text){
  const el=document.createElement("div");
  el.className="diffcard";
  let html='<div class="d-name">diff: '+esc(name||"tool")+"</div>";
  for(const ln of String(text).split("\\n")){
    let cls="d-ctx";
    if(ln.startsWith("+"))cls="d-add";
    else if(ln.startsWith("-"))cls="d-del";
    else if(ln.startsWith("@@"))cls="d-hunk";
    html+='<div class="'+cls+'">'+esc(ln)+"</div>";
  }
  el.innerHTML=html;
  const box=$("events");box.appendChild(el);box.scrollTop=box.scrollHeight;
}
async function refreshHealth(){
  try{
    const h=await (await fetch("/api/health")).json();
    const b=$("health");b.textContent=h.ok?"server ok":"server unreachable";
    b.className="badge "+(h.ok?"ok":"bad");
    $("baseurl").textContent=h.base_url||"";
  }catch(e){$("health").textContent="api error";}
}
async function refreshModels(){
  const data=await (await fetch("/api/models")).json();
  const tb=$("catalog").querySelector("tbody");tb.innerHTML="";
  const sel=$("model");const prev=sel.value;sel.innerHTML="";
  const seen=new Set();
  for(const m of data.models||[]){
    const tags=m.tags||[];
    const isEmbedOnly=tags.length>0&&tags.every(t=>t==="embed"||t==="embedding"||t==="rerank");
    const tr=document.createElement("tr");
    tr.style.cursor=isEmbedOnly?"default":"pointer";
    tr.innerHTML="<td>"+esc(m.name)+"</td><td>"+tags.map(t=>'<span class=tag>'+
      esc(t)+"</span>").join("")+"</td><td>"+(m.reasoning?"yes":"")+
      "</td><td>"+(m.supports_tools?"yes":"")+"</td>";
    if(!isEmbedOnly){
      tr.onclick=()=>{sel.value=m.name;};
    }
    tb.appendChild(tr);
    if(!isEmbedOnly&&!seen.has(m.name)){
      seen.add(m.name);
      const o=document.createElement("option");o.value=m.name;
      o.textContent=m.name;sel.appendChild(o);
    }
  }
  if(prev&&seen.has(prev))sel.value=prev;
  else if(sel.options.length>0)sel.selectedIndex=0;
}
function setMode(m){mode=m;
  $("mode-agent").className=m==="agent"?"on":"";
  $("mode-orchestrate").className=m==="orchestrate"?"on":"";
  $("ckpt-row").style.display=m==="orchestrate"?"":"none";
  if(m==="orchestrate")refreshCheckpoints();}
$("mode-agent").onclick=()=>setMode("agent");
$("mode-orchestrate").onclick=()=>setMode("orchestrate");
$("btn-refresh").onclick=refreshModels;
$("btn-scan").onclick=async()=>{log("info","scanning disk...");
  const r=await (await fetch("/api/scan",{method:"POST"})).json();
  log("info","scan: "+((r.scanned||[]).map(s=>s.name).join(", ")||"(none new)"));refreshModels();};
$("btn-discover").onclick=async()=>{
  const r=await (await fetch("/api/discover",{method:"POST"})).json();
  if(r.error){log("error",r.error);return;}
  log("info","discovered: "+((r.discovered||[]).map(s=>s.name).join(", ")||"(none new)"));
  refreshModels();};
let ckptIndex={};
function renderCheckpointInspector(c){
  const box=$("ckpt-inspector");
  if(!c){box.style.display="none";return;}
  $("ci-goal").textContent="goal: "+(c.goal||"(no goal)");
  const stepsBox=$("ci-steps");stepsBox.innerHTML="";
  for(const s of (c.completed_steps||[])){
    const el=document.createElement("span");el.className="ci-step";
    el.innerHTML="<b>#"+esc(s.id)+"</b> "+esc(s.worker)+" — "+esc(s.task)+
      " <span title=\""+esc(s.output_preview||"")+"\">["+esc(s.status||"")+"]</span>";
    stepsBox.appendChild(el);
  }
  const st=c.state||{};const keys=Object.keys(st);
  $("ci-state").textContent=keys.length?
    "blackboard: "+keys.map(k=>k+"="+st[k]).join("  ") : "blackboard: (empty)";
  box.style.display="";
}
async function refreshCheckpoints(){
  try{
    const data=await (await fetch("/api/checkpoints")).json();
    const sel=$("checkpoints");const prev=sel.value;sel.innerHTML="";ckptIndex={};
    const blank=document.createElement("option");blank.value="";blank.textContent="(none)";
    sel.appendChild(blank);
    for(const c of data.checkpoints||[]){
      ckptIndex[c.path]=c;
      const o=document.createElement("option");o.value=c.path;
      o.textContent=c.name+" — "+(c.goal||"(no goal)")+" ("+(c.completed_steps||[]).length+" done)";
      sel.appendChild(o);
    }
    if(prev)sel.value=prev;
    renderCheckpointInspector(ckptIndex[sel.value]||null);
  }catch(e){log("error","checkpoint list failed: "+String(e));}
}
$("btn-refresh-ckpt").onclick=refreshCheckpoints;
$("checkpoints").onchange=()=>{
  const p=$("checkpoints").value;
  if(p)$("checkpoint").value=p;
  renderCheckpointInspector(ckptIndex[p]||null);
};
function resetTelemetry(){
  $("s-tps").textContent="0";$("s-prompt").textContent="0";$("s-completion").textContent="0";
  $("s-total").textContent="0";$("s-latency").textContent="0";
  $("steps").querySelector("tbody").innerHTML="";
}
function telemetry(t){if(!t)return;
  if(t.tokens_per_sec!=null)$("s-tps").textContent=t.tokens_per_sec;
  if(t.prompt_tokens!=null)$("s-prompt").textContent=t.prompt_tokens;
  if(t.completion_tokens!=null)$("s-completion").textContent=t.completion_tokens;
  if(t.total_tokens!=null)$("s-total").textContent=t.total_tokens;
  if(t.duration_ms!=null)$("s-latency").textContent=Math.round(t.duration_ms);
}
function stepRow(t){
  const tr=document.createElement("tr");
  tr.innerHTML="<td>"+(t.step_id||"")+"</td><td>"+(t.worker||"")+"</td><td>"+(t.model||"")+
    "</td><td>"+Math.round(t.duration_ms||0)+"</td><td>"+(t.tokens_per_sec||0)+
    "</td><td>"+(t.prompt_tokens||0)+"</td><td>"+(t.completion_tokens||0)+
    "</td><td>"+(t.total_tokens||0)+"</td><td>"+(t.tool_calls||0)+"</td>";
  $("steps").querySelector("tbody").appendChild(tr);
}
let running=false;
let abortCtl=null;
let runId=null;
async function run(resume){
  if(running)return;running=true;$("btn-run").disabled=true;$("btn-stop").disabled=false;
  resetTelemetry();
  runId=(crypto.randomUUID?crypto.randomUUID():String(Date.now())+"-"+Math.random());
  const body={mode:mode,model:$("model").value,prompt:$("prompt").value,
    edit:$("edit").checked,checkpoint:$("checkpoint").value,resume:!!resume,
    max_steps:parseInt($("maxSteps").value,10)||8};
  const mt=parseInt($("maxTokens").value,10);
  if(mt>0)body.max_tokens=mt;
  if(resume&&!body.checkpoint){log("error","resume needs a checkpoint path");
    running=false;$("btn-run").disabled=false;$("btn-stop").disabled=true;return;}
  log("info","starting "+mode+" run...");
  abortCtl=new AbortController();
  try{
    const resp=await fetch("/api/run",{method:"POST",headers:{"Content-Type":"application/json",
      "X-Run-Id":runId},body:JSON.stringify(body),signal:abortCtl.signal});
    const reader=resp.body.getReader();const dec=new TextDecoder();let buf="";
    while(true){
      const {done,value}=await reader.read();if(done)break;
      buf+=dec.decode(value,{stream:true});
      let idx;
      while((idx=buf.indexOf("\\n\\n"))>=0){
        const frame=buf.slice(0,idx);buf=buf.slice(idx+2);
        const line=frame.split("\\n").find(l=>l.startsWith("data: "));
        if(!line)continue;
        const ev=JSON.parse(line.slice(6));
        handleEvent(ev);
      }
    }
  }catch(e){
    if(e&&e.name==="AbortError")log("info","== stopped ==");
    else log("error",String(e));
  }
  running=false;abortCtl=null;runId=null;
  $("btn-run").disabled=false;$("btn-stop").disabled=true;
}
$("btn-stop").onclick=async()=>{
  if(abortCtl)abortCtl.abort();
  if(runId){try{await fetch("/api/cancel",{method:"POST",
    headers:{"Content-Type":"application/json","X-Run-Id":runId},
    body:JSON.stringify({run_id:runId})});}catch(e){}}
};
function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}
function renderToolResult(ev){
  const out=ev.output||"";
  const head="tool result: "+esc(ev.name||"");
  if(!/^(---|\x2b\x2b\x2b|@@)/m.test(out)){log("tool_result",head+"\\n"+esc(out));return;}
  let html='<div class="diff-card"><div>'+head+'</div>';
  for(const ln of out.split("\\n")){
    let cls="";
    if(ln.startsWith("---")||ln.startsWith("+++"))cls="diff-name";
    else if(ln.startsWith("@@"))cls="diff-hunk";
    else if(ln.startsWith("+"))cls="diff-add";
    else if(ln.startsWith("-"))cls="diff-del";
    html+='<div class="'+cls+'">'+esc(ln)+"</div>";
  }
  html+="</div>";
  const el=document.createElement("div");
  el.className="e-tool_result";
  el.innerHTML='<span class="t">'+new Date().toLocaleTimeString()+"</span> "+html;
  const box=$("events");box.appendChild(el);box.scrollTop=box.scrollHeight;
}
function handleEvent(ev){
  switch(ev.type){
    case "content":log("content",ev.delta);break;
    case "reasoning":log("reasoning",ev.delta);break;
    case "tool_call":log("tool_call","tool: "+ev.name+" "+(ev.arguments||""));break;
    case "tool_result":renderToolResult(ev);break;
    case "tool_result":
      if(isDiff(ev.output))diffCard(ev.name,ev.output);
      else log("tool_result","result: "+ev.name);
      break;
    case "step_start":log("step_start","["+ev.step_id+"] "+ev.worker+" via "+ev.model);break;
    case "step_done":log("step_done","["+ (ev.telemetry.step_id||"") +"] done");
      if(ev.telemetry){stepRow(ev.telemetry);telemetry(ev.telemetry);}break;
    case "checkpoint_saved":log("step_done","checkpoint saved");break;
    case "checkpoint_loaded":log("step_done","checkpoint loaded");break;
    case "plan_ready":log("info","plan: "+(ev.plan||[]).map(s=>s.step_id+":"+s.worker).join(", "));
      break;
    case "telemetry":telemetry(ev);break;
    case "done":log("content","== done ==");telemetry(ev.telemetry);break;
    case "cancelled":log("error","== cancelled ==");break;
    case "error":log("error",ev.message);break;
    default:log("info",JSON.stringify(ev));
  }
}
$("btn-run").onclick=()=>run(false);
$("btn-resume").onclick=()=>run(true);
refreshHealth();refreshModels();setInterval(refreshHealth,10000);
</script>
</body>
</html>
"""
