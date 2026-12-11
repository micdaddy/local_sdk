"""Live-server tests for the ``local_sdk.ui`` dashboard."""

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from local_sdk import ui
from local_sdk._checkpoint import save_checkpoint
from local_sdk.client import ChatResult
from local_sdk.orchestrator import PlanStep


class FakeClient:
    """Minimal stand-in for :class:`~local_sdk.client.Client`."""

    def __init__(self) -> None:
        self.base_url = "http://fake:1234/v1"

    def health(self) -> bool:
        return True

    def list_models(self):
        return [{"id": "qwen4"}, {"id": "gemma4"}]

    def stream_tool_loop(self, messages, dispatch, **kwargs):
        yield "content", "hello", ChatResult(content="hello", model="fake")
        yield "done", None, ChatResult(content="hello", model="fake")


def _start_server(tmp_path, monkeypatch, checkpoint_dir=None) -> tuple:
    """Boot a live dashboard server on an ephemeral port."""
    monkeypatch.setenv("LOCAL_SDK_MODELS_FILE", str(tmp_path / "models.json"))
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: ui.DashboardHandler(
            *args,
            client=FakeClient(),
            models_dir=tmp_path / "models.json",
            checkpoint_dir=checkpoint_dir,
            **kwargs
        ),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def _get(base_url: str, path: str):
    with urllib.request.urlopen(f"{base_url}{path}", timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def _post(base_url: str, path: str, payload: dict, stream: bool = False, headers: dict = None):
    request = urllib.request.Request(
        f"{base_url}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    resp = urllib.request.urlopen(request, timeout=10)
    if stream:
        return resp
    with resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_get_index_serves_dashboard(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        status, body = _get(base, "/")
        assert status == 200
        assert "local_sdk dashboard" in body
        assert "Model Catalog" in body
        assert "/api/run" in body
    finally:
        server.shutdown()
        server.server_close()


def test_get_api_models_lists_registry(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        status, body = _get(base, "/api/models")
        assert status == 200
        payload = json.loads(body)
        names = [m["name"] for m in payload["models"]]
        assert "qwen4" in names
    finally:
        server.shutdown()
        server.server_close()


def test_post_api_scan_saves_models(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        model_dir = tmp_path / "ggufs"
        model_dir.mkdir()
        (model_dir / "test-model-00001-of-00002.gguf").write_bytes(b"x")
        (model_dir / "test-model-00002-of-00002.gguf").write_bytes(b"x")
        monkeypatch.setattr(ui, "auto_model_roots", lambda: [model_dir])
        status, payload = _post(base, "/api/scan", {})
        assert status == 200
        assert [s["name"] for s in payload["scanned"]] == ["test-model"]
        assert payload["saved"]
        assert any(m["name"] == "test-model" for m in payload["models"])
        assert (tmp_path / "models.json").is_file()
    finally:
        server.shutdown()
        server.server_close()


def test_post_api_run_streams_sse_events(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(
            ui,
            "_agent_events",
            lambda client, payload, cancel_event=None: iter(
                [
                    {"type": "step_start", "step_id": 1, "worker": "agent", "model": "fake"},
                    {"type": "content", "delta": "hi "},
                    {"type": "content", "delta": "there"},
                    {"type": "telemetry", "tokens_per_sec": 12.5, "duration_ms": 42},
                    {"type": "done", "answer": "hi there", "telemetry": {"total_tokens": 7}},
                ]
            ),
        )
        resp = _post(base, "/api/run", {"mode": "agent", "prompt": "hello"}, stream=True)
        with resp:
            assert resp.headers["Content-Type"] == "text/event-stream"
            raw = resp.read().decode("utf-8")
        events = [
            json.loads(line[len("data: "):])
            for line in raw.splitlines()
            if line.startswith("data: ")
        ]
        types = [e["type"] for e in events]
        assert types == ["step_start", "content", "content", "telemetry", "done"]
        assert events[1]["delta"] == "hi "
        assert events[-1]["answer"] == "hi there"
    finally:
        server.shutdown()
        server.server_close()


def test_agent_events_emits_tool_result_with_output(monkeypatch):
    from local_sdk.tools import ToolStreamEvent

    def fake_stream(client, prompt, registry, **kwargs):
        yield ToolStreamEvent(
            type="tool_call",
            call={"id": "c1", "function": {"name": "read_file", "arguments": "{}"}},
        )
        yield ToolStreamEvent(
            type="tool_result",
            call={"id": "c1", "function": {"name": "read_file", "arguments": "{}"}},
            output="--- a/notes.txt\n+++ b/notes.txt\n@@ -1 +1 @@\n-old\n+new",
        )
        yield ToolStreamEvent(type="done", result=None)

    monkeypatch.setattr(ui, "stream_tool_loop", fake_stream)
    events = list(ui._agent_events(FakeClient(), {"prompt": "hi"}))
    tool_results = [e for e in events if e["type"] == "tool_result"]
    assert len(tool_results) == 1
    assert tool_results[0]["name"] == "read_file"
    assert "--- a/notes.txt" in tool_results[0]["output"]
    assert "+new" in tool_results[0]["output"]


def test_index_html_renders_inline_diff_card():
    assert ".diffcard" in ui.INDEX_HTML
    assert "isDiff" in ui.INDEX_HTML
    assert "diffCard" in ui.INDEX_HTML
    assert "d-add" in ui.INDEX_HTML and "d-del" in ui.INDEX_HTML and "d-hunk" in ui.INDEX_HTML
    assert 'case "tool_result"' in ui.INDEX_HTML


def test_index_html_includes_max_steps_and_max_tokens_controls():
    assert 'id="maxSteps"' in ui.INDEX_HTML
    assert 'min="1"' in ui.INDEX_HTML and 'max="50"' in ui.INDEX_HTML
    assert 'id="maxTokens"' in ui.INDEX_HTML
    assert 'min="64"' in ui.INDEX_HTML and 'max="32768"' in ui.INDEX_HTML
    assert "placeholder=\"Max tokens\"" in ui.INDEX_HTML
    # The run() JS must forward both values to POST /api/run.
    assert "max_steps" in ui.INDEX_HTML
    assert "max_tokens" in ui.INDEX_HTML
    assert '$("maxSteps")' in ui.INDEX_HTML and '$("maxTokens")' in ui.INDEX_HTML


def test_agent_events_forwards_max_steps(monkeypatch):
    from local_sdk.tools import ToolStreamEvent

    seen = {}

    def fake_stream(client, prompt, registry, **kwargs):
        seen.update(kwargs)
        yield ToolStreamEvent(type="done", result=None)

    monkeypatch.setattr(ui, "stream_tool_loop", fake_stream)
    list(ui._agent_events(FakeClient(), {"prompt": "hi", "max_steps": 3}))
    assert seen["max_steps"] == 3

    # Default is 8 when unset; values are clamped to 1..50.
    list(ui._agent_events(FakeClient(), {"prompt": "hi"}))
    assert seen["max_steps"] == 8
    list(ui._agent_events(FakeClient(), {"prompt": "hi", "max_steps": 999}))
    assert seen["max_steps"] == 50
    list(ui._agent_events(FakeClient(), {"prompt": "hi", "max_steps": -4}))
    assert seen["max_steps"] == 1


def test_agent_events_enforces_max_tokens_budget(monkeypatch):
    from local_sdk.tools import ToolStreamEvent

    seen = {}

    def fake_stream(client, prompt, registry, **kwargs):
        seen.update(kwargs)
        # 280 chars -> 70 estimated tokens per delta.
        yield ToolStreamEvent(type="content", delta="x" * 280)
        yield ToolStreamEvent(type="content", delta="y" * 280)
        yield ToolStreamEvent(type="done", result=None)

    monkeypatch.setattr(ui, "stream_tool_loop", fake_stream)
    # 70 estimated tokens from the first delta exceeds the clamped 64 floor.
    events = list(ui._agent_events(FakeClient(), {"prompt": "hi", "max_tokens": 10}))
    assert seen["max_tokens"] == 64  # clamped up from 10 into 64..32768
    types = [e["type"] for e in events]
    assert types == ["step_start", "content", "error"]
    assert "token budget cap" in events[-1]["message"]
    assert "max_tokens=64" in events[-1]["message"]

    # A generous budget never trips the cap and ends with done.
    seen.clear()
    events = list(ui._agent_events(FakeClient(), {"prompt": "hi", "max_tokens": 32768}))
    assert [e["type"] for e in events] == ["step_start", "content", "content"]

    # No max_tokens -> not forwarded, no budget check.
    seen.clear()
    events = list(ui._agent_events(FakeClient(), {"prompt": "hi"}))
    assert "max_tokens" not in seen
    assert [e["type"] for e in events] == ["step_start", "content", "content"]


def _parse_sse(raw: str) -> list:
    """Decode SSE ``data:`` frames from a raw response body."""
    return [
        json.loads(line[len("data: "):])
        for line in raw.splitlines()
        if line.startswith("data: ")
    ]


def test_get_api_checkpoints_lists_saved_files(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch, checkpoint_dir=tmp_path / "checkpoints")
    try:
        status, body = _get(base, "/api/checkpoints")
        assert status == 200
        assert json.loads(body)["checkpoints"] == []

        plan = [PlanStep(step_id=1, worker="explorer", instruction="look around")]
        save_checkpoint(
            tmp_path / "checkpoints" / "run-a.json",
            goal="audit the repo",
            plan=plan,
            completed={},
            board={},
        )
        status, body = _get(base, "/api/checkpoints")
        assert status == 200
        payload = json.loads(body)
        assert len(payload["checkpoints"]) == 1
        entry = payload["checkpoints"][0]
        assert entry["name"] == "run-a.json"
        assert entry["goal"] == "audit the repo"
        assert entry["completed_steps"] == []
        assert entry["state"] == {}
        assert entry["path"].endswith("run-a.json")
    finally:
        server.shutdown()
        server.server_close()


def test_get_api_checkpoints_includes_completed_steps_and_state(tmp_path, monkeypatch) -> None:
    from local_sdk.orchestrator import StepResult

    server, base = _start_server(tmp_path, monkeypatch, checkpoint_dir=tmp_path / "checkpoints")
    try:
        plan = [
            PlanStep(step_id=1, worker="explorer", instruction="look around"),
            PlanStep(step_id=2, worker="writer", instruction="write the report"),
        ]
        completed = {
            1: StepResult(
                step=plan[0], model="fake", output="found " + "x" * 400
            ),
        }
        save_checkpoint(
            tmp_path / "checkpoints" / "run-b.json",
            goal="audit the repo",
            plan=plan,
            completed=completed,
            board={"findings": ["bug one", "bug two"], "count": 2},
        )
        status, body = _get(base, "/api/checkpoints")
        assert status == 200
        entry = json.loads(body)["checkpoints"][0]
        steps = entry["completed_steps"]
        assert len(steps) == 1
        step = steps[0]
        assert step["id"] == 1
        assert step["worker"] == "explorer"
        assert step["task"] == "look around"
        assert step["status"] == "done"
        # Output preview is truncated for display.
        assert len(step["output_preview"]) <= ui._OUTPUT_PREVIEW_LIMIT + 1
        assert step["output_preview"].startswith("found ")
        state = entry["state"]
        assert state["count"] == 2
        # Non-scalar board values are repr-rendered for safe display.
        assert state["findings"] == "['bug one', 'bug two']"
    finally:
        server.shutdown()
        server.server_close()


def test_index_html_includes_checkpoint_inspector():
    html = ui.INDEX_HTML
    # Markup: the inspector panel and its slots.
    assert 'id="ckpt-inspector"' in html
    assert "Checkpoint Inspector" in html
    assert 'id="ci-goal"' in html
    assert 'id="ci-steps"' in html
    assert 'id="ci-state"' in html
    # Script: rendering + wiring into selection, before Run/Resume.
    assert "renderCheckpointInspector" in html
    assert "ckptIndex" in html
    assert 'output_preview' in html
    assert 'blackboard:' in html
    # The onchange handler must both fill the checkpoint path and refresh
    # the inspector panel.
    assert 'renderCheckpointInspector(ckptIndex[p]||null)' in html


def test_api_checkpoints_truncates_oversized_board_and_outputs(tmp_path, monkeypatch) -> None:
    """The enriched payload must stay display-safe for huge checkpoints."""
    from local_sdk.orchestrator import StepResult

    server, base = _start_server(tmp_path, monkeypatch, checkpoint_dir=tmp_path / "checkpoints")
    try:
        steps = [
            PlanStep(step_id=i, worker=f"w{i}", instruction="do " + "y" * 300)
            for i in range(1, 6)
        ]
        completed = {
            s.step_id: StepResult(step=s, model="fake", output="z" * 5000) for s in steps
        }
        board = {f"k{i}": "v" * 400 for i in range(ui._BOARD_PREVIEW_LIMIT + 10)}
        save_checkpoint(
            tmp_path / "checkpoints" / "run-c.json",
            goal="big checkpoint",
            plan=steps,
            completed=completed,
            board=board,
        )
        status, body = _get(base, "/api/checkpoints")
        assert status == 200
        entry = json.loads(body)["checkpoints"][0]

        assert len(entry["completed_steps"]) == len(steps)
        for step in entry["completed_steps"]:
            assert len(step["output_preview"]) <= ui._OUTPUT_PREVIEW_LIMIT + 1
            assert len(step["task"]) > 0

        # Only a bounded number of blackboard entries are surfaced, each truncated.
        assert len(entry["state"]) == ui._BOARD_PREVIEW_LIMIT
        for value in entry["state"].values():
            assert isinstance(value, str)
            assert len(value) <= ui._BOARD_VALUE_LIMIT + 1
    finally:
        server.shutdown()
        server.server_close()


def test_api_checkpoints_skips_unreadable_files(tmp_path, monkeypatch) -> None:
    """Corrupt or non-object checkpoint files are skipped, not fatal."""
    ckpt_dir = tmp_path / "checkpoints"
    server, base = _start_server(tmp_path, monkeypatch, checkpoint_dir=ckpt_dir)
    try:
        (ckpt_dir).mkdir(parents=True, exist_ok=True)
        (ckpt_dir / "broken.json").write_text("{not json", encoding="utf-8")
        (ckpt_dir / "list.json").write_text("[1, 2, 3]", encoding="utf-8")
        save_checkpoint(
            ckpt_dir / "good.json",
            goal="fine",
            plan=[],
            completed={},
            board={"a": 1},
        )
        status, body = _get(base, "/api/checkpoints")
        assert status == 200
        entries = json.loads(body)["checkpoints"]
        assert [e["name"] for e in entries] == ["good.json"]
        assert entries[0]["state"] == {"a": 1}
    finally:
        server.shutdown()
        server.server_close()


def test_post_api_run_forwards_resume_payload(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        captured = {}

        def fake_orchestrate(client, payload, cancel_event=None):
            captured.update(payload)
            yield {"type": "cancelled", "message": "test"}

        monkeypatch.setattr(ui, "_orchestrate_events", fake_orchestrate)
        resp = _post(
            base,
            "/api/run",
            {
                "mode": "orchestrate",
                "prompt": "audit the repo",
                "checkpoint_path": str(tmp_path / "run-a.json"),
                "resume": True,
            },
            stream=True,
        )
        with resp:
            resp.read()
        assert captured["checkpoint_path"] == str(tmp_path / "run-a.json")
        assert captured["resume"] is True
        assert captured["mode"] == "orchestrate"
    finally:
        server.shutdown()
        server.server_close()


def test_post_api_cancel_stops_run_with_cancelled_event(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        seen = {}

        def fake_agent(client, payload, cancel_event=None):
            seen["cancel_event"] = cancel_event
            yield {"type": "step_start", "step_id": 1, "worker": "agent", "model": "fake"}
            assert cancel_event is not None
            while not cancel_event.wait(0.5):
                yield {"type": "content", "delta": "working..."}
            yield {"type": "cancelled", "telemetry": {"steps": 1}}

        monkeypatch.setattr(ui, "_agent_events", fake_agent)
        run_id = "test-run-1"
        resp = _post(
            base,
            "/api/run",
            {"mode": "agent", "prompt": "hello"},
            stream=True,
            headers={"X-Run-Id": run_id},
        )
        deadline = time.monotonic() + 5
        while not seen.get("cancel_event") and time.monotonic() < deadline:
            time.sleep(0.02)
        assert seen.get("cancel_event") is not None
        status, payload = _post(base, "/api/cancel", {"run_id": run_id})
        assert status == 200
        assert payload == {"ok": True, "run_id": run_id}
        with resp:
            events = _parse_sse(resp.read().decode("utf-8"))
        assert [e["type"] for e in events] == ["step_start", "cancelled"]
        # The run is released from the active-run registry once it finishes.
        assert run_id not in ui._ACTIVE_RUNS
    finally:
        server.shutdown()
        server.server_close()


def test_post_api_cancel_unknown_run_returns_404(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        request = urllib.request.Request(
            f"{base}/api/cancel",
            data=json.dumps({"run_id": "does-not-exist"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
            assert "no active run" in exc.read().decode("utf-8")
        else:
            raise AssertionError("expected HTTP 404 for unknown run id")
    finally:
        server.shutdown()
        server.server_close()