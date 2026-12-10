"""Live-server tests for the ``local_sdk.ui`` dashboard."""

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from local_sdk import ui
from local_sdk.client import ChatResult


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


def _start_server(tmp_path, monkeypatch) -> tuple:
    """Boot a live dashboard server on an ephemeral port."""
    monkeypatch.setenv("LOCAL_SDK_MODELS_FILE", str(tmp_path / "models.json"))
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: ui.DashboardHandler(
            *args, client=FakeClient(), models_dir=tmp_path / "models.json", **kwargs
        ),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    return server, f"http://{host}:{port}"


def _get(base_url: str, path: str):
    with urllib.request.urlopen(f"{base_url}{path}", timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def _post(base_url: str, path: str, payload: dict, stream: bool = False):
    request = urllib.request.Request(
        f"{base_url}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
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
            lambda client, payload: iter(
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