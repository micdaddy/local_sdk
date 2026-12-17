"""Live-server tests for the ``local_sdk.ui`` dashboard."""

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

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


class TestContextSessionStore:
    """Unit tests for ContextSessionStore."""

    def test_init_creates_default_scopes(self, tmp_path, monkeypatch) -> None:
        """ContextSessionStore initializes with empty Personal/Work scopes."""
        store = ui.ContextSessionStore()
        store._ensure_scopes()
        scopes = store.get_scopes()
        assert scopes == ["Personal", "Work"]

    def test_get_scope_returns_data(self, tmp_path, monkeypatch) -> None:
        """get_scope returns scope data, creating it if missing."""
        store = ui.ContextSessionStore()
        data = store.get_scope("Personal")
        assert data["total_runs"] == 0
        assert data["avg_tokens_per_sec"] == 0.0
        assert data["active_model"] == ""
        assert data["recent_tasks"] == []

    def test_record_run_updates_counters(self, tmp_path, monkeypatch) -> None:
        """record_run updates total_runs, avg_tokens_per_sec, active_model, and recent_tasks."""
        store = ui.ContextSessionStore()

        result = {
            "prompt": "test prompt",
            "telemetry": {
                "total_tokens": 100,
                "duration_ms": 1000,
            },
            "model": "fake-model",
        }

        store.record_run("Personal", result)
        data = store.get_scope("Personal")

        assert data["total_runs"] == 1
        # avg_tokens_per_sec = 100 / (1000/1000) = 100
        assert data["avg_tokens_per_sec"] == 100.0
        assert data["active_model"] == "fake-model"
        assert len(data["recent_tasks"]) == 1
        assert data["recent_tasks"][0] == "test prompt"

    def test_record_run_keeps_last_10_tasks(self, tmp_path, monkeypatch) -> None:
        """record_run keeps only the last 10 task titles in recent_tasks."""
        store = ui.ContextSessionStore()

        titles = [f"task{i}" for i in range(15)]
        for title in titles:
            store.record_run(
                "Personal",
                {"prompt": title, "telemetry": {"total_tokens": 10, "duration_ms": 100}},
            )

        data = store.get_scope("Personal")
        assert len(data["recent_tasks"]) == 10

    def test_clear_scope_resets_to_defaults(self, tmp_path, monkeypatch) -> None:
        """clear_scope resets the scope to default values."""
        index_path = tmp_path / ".local_sdk_sessions.json"

        store = ui.ContextSessionStore(index_path=index_path)

        # First record a run to set up some state
        store.record_run(
            "Personal",
            {"prompt": "test", "telemetry": {"total_tokens": 100, "duration_ms": 1000}},
        )
        data = store.get_scope("Personal")
        assert data["total_runs"] == 1

        # Now clear the scope
        store.clear_scope("Personal")
        data = store.get_scope("Personal")

        assert data["total_runs"] == 0
        assert data["avg_tokens_per_sec"] == 0.0
        assert data["active_model"] == ""
        assert data["recent_tasks"] == []

    def test_get_all_returns_all_scopes(self, tmp_path, monkeypatch) -> None:
        """get_all returns a copy of all scopes' data."""
        index_path = tmp_path / ".local_sdk_sessions.json"
        store = ui.ContextSessionStore(index_path=index_path)

        store.record_run(
            "Personal",
            {"prompt": "p1", "telemetry": {"total_tokens": 10, "duration_ms": 100}},
        )
        store.record_run(
            "Work",
            {"prompt": "w1", "telemetry": {"total_tokens": 20, "duration_ms": 200}},
        )

        all_data = store.get_all()
        assert "Personal" in all_data
        assert "Work" in all_data
        assert all_data["Personal"]["total_runs"] == 1
        assert all_data["Work"]["total_runs"] == 1

    def test_persistence_with_index_path(self, tmp_path, monkeypatch) -> None:
        """ContextSessionStore persists and loads data from the index file."""
        index_path = tmp_path / ".local_sdk_sessions.json"

        store1 = ui.ContextSessionStore(index_path=index_path)
        store1.record_run(
            "Personal",
            {"prompt": "persist_test", "telemetry": {"total_tokens": 50, "duration_ms": 500}},
        )

        # Verify the data was written
        content = index_path.read_text(encoding="utf-8")
        assert "persist_test" in content
        assert "Personal" in content

        # Create a new store and verify it loads the persisted data
        store2 = ui.ContextSessionStore(index_path=index_path)
        data = store2.get_scope("Personal")
        assert data["total_runs"] == 1
        assert data["recent_tasks"][0] == "persist_test"

    def test_load_from_nonexistent_file_creates_defaults(self, tmp_path, monkeypatch) -> None:
        """ContextSessionStore loads from a non-existent file and creates defaults."""
        index_path = tmp_path / ".local_sdk_sessions.json"
        store = ui.ContextSessionStore(index_path=index_path)
        store._ensure_scopes()
        scopes = store.get_scopes()
        assert scopes == ["Personal", "Work"]
        data = store.get_scope("Personal")
        assert data["total_runs"] == 0

    def test_load_from_corrupted_file_creates_defaults(self, tmp_path, monkeypatch) -> None:
        """ContextSessionStore loads from a corrupted file and creates defaults."""
        index_path = tmp_path / ".local_sdk_sessions.json"
        index_path.write_text("corrupted json {{{", encoding="utf-8")

        store = ui.ContextSessionStore(index_path=index_path)
        store._ensure_scopes()
        scopes = store.get_scopes()
        assert scopes == ["Personal", "Work"]
        data = store.get_scope("Personal")
        assert data["total_runs"] == 0


class TestApiContextEndpoint:
    """Unit tests for /api/context GET/POST endpoints."""

    def test_get_api_context_returns_scope_data(self, tmp_path, monkeypatch) -> None:
        """GET /api/context returns the scope's data."""
        server, base = _start_server(tmp_path, monkeypatch)
        try:
            status, resp = _get(base, "/api/context")
            assert status == 200
            payload = json.loads(resp)
            assert payload["ok"]
            assert payload["scope"] == "Personal"
            assert payload["data"]["total_runs"] == 0
            assert payload["data"]["recent_tasks"] == []
        finally:
            server.shutdown()

    def test_get_api_context_with_scope_param(self, tmp_path, monkeypatch) -> None:
        """GET /api/context?scope=Work returns the Work scope's data."""
        server, base = _start_server(tmp_path, monkeypatch)
        try:
            status, resp = _get(base, "/api/context?scope=Work")
            assert status == 200
            payload = json.loads(resp)
            assert payload["scope"] == "Work"
            assert payload["data"]["total_runs"] == 0
        finally:
            server.shutdown()

    def test_post_api_context_record_creates_scope(self, tmp_path, monkeypatch) -> None:
        """POST /api/context?action=record creates scope data if missing."""
        server, base = _start_server(tmp_path, monkeypatch)
        try:
            payload = {"action": "record", "scope": "Work", "context": "new-work-task"}
            status, resp = _post(base, "/api/context", payload)
            assert status == 200
            assert resp["ok"]
            assert resp["scope"] == "Work"
            assert resp["action"] == "record"

            # Verify the scope was created and updated
            server2, base2 = _start_server(tmp_path, monkeypatch)
            try:
                status, resp2 = _get(base2, "/api/context?scope=Work")
                assert status == 200
                payload2 = json.loads(resp2)
                # The "context" field updates active_model, not recent_tasks
                assert payload2["data"]["active_model"] == "new-work-task"
            finally:
                server2.shutdown()
        finally:
            server.shutdown()

    def test_post_api_context_clear(self, tmp_path, monkeypatch) -> None:
        """POST /api/context?action=clear clears the scope's data."""
        server, base = _start_server(tmp_path, monkeypatch)
        try:
            # First record a run to set up state
            payload1 = {"action": "record", "scope": "Personal", "context": "task1"}
            _post(base, "/api/context", payload1)

            # Now clear the scope
            payload2 = {"action": "clear", "scope": "Personal"}
            status, resp = _post(base, "/api/context", payload2)
            assert status == 200
            assert resp["ok"]
            assert resp["action"] == "cleared"

            # Verify the scope was cleared
            server2, base2 = _start_server(tmp_path, monkeypatch)
            try:
                status, resp2 = _get(base2, "/api/context?scope=Personal")
                assert status == 200
                payload2 = json.loads(resp2)
                assert payload2["data"]["total_runs"] == 0
                assert payload2["data"]["recent_tasks"] == []
            finally:
                server2.shutdown()
        finally:
            server.shutdown()

    def test_post_api_context_record_missing_scope(self, tmp_path, monkeypatch) -> None:
        """POST /api/context?action=record returns 400 if scope is missing."""
        server, base = _start_server(tmp_path, monkeypatch)
        try:
            payload = {"action": "record", "context": "some-task"}
            request = urllib.request.Request(
                f"{base}/api/context",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                urllib.request.urlopen(request, timeout=5)
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
                assert "scope is required" in exc.read().decode("utf-8")
            else:
                raise AssertionError("expected HTTP 400 for missing scope")
        finally:
            server.shutdown()

    def test_post_api_context_record_invalid_scope(self, tmp_path, monkeypatch) -> None:
        """POST /api/context?action=record returns 400 if scope is not 'Personal' or 'Work'."""
        server, base = _start_server(tmp_path, monkeypatch)
        try:
            payload = {"action": "record", "scope": "Invalid", "context": "some-task"}
            request = urllib.request.Request(
                f"{base}/api/context",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                urllib.request.urlopen(request, timeout=5)
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
                assert "scope must be" in exc.read().decode("utf-8")
            else:
                raise AssertionError("expected HTTP 400 for invalid scope")
        finally:
            server.shutdown()


# Add remaining tests for /api/run that involve context logging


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
            **kwargs,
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
    try:
        resp = urllib.request.urlopen(request, timeout=10)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))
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


def test_post_api_media_probe_success(tmp_path, monkeypatch) -> None:
    """POST /api/media/probe returns 200 with patched probe_media."""
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        from local_sdk import media

        def fake_probe(media_path: str) -> dict:
            return {"duration_sec": 10.0, "width": 1280, "height": 720, "has_audio": True}

        monkeypatch.setattr(media, "probe_media", fake_probe)

        payload = {"source": str(tmp_path / "clip.mp4")}
        status, resp = _post(base, "/api/media/probe", payload)
        assert status == 200
        data = resp
        assert data["ok"]
        assert data["meta"]["duration_sec"] == 10.0
    finally:
        server.shutdown()


def test_post_api_media_probe_missing_source(tmp_path, monkeypatch) -> None:
    """POST /api/media/probe returns 400 when source is missing."""
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        from local_sdk import media

        def fake_probe(media_path: str) -> dict:
            return {"duration_sec": 10.0}

        monkeypatch.setattr(media, "probe_media", fake_probe)

        payload = {"source": ""}
        request = urllib.request.Request(
            f"{base}/api/media/probe",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
            assert "source is required" in exc.read().decode("utf-8")
        else:
            raise AssertionError("expected HTTP 400 for missing source")
    finally:
        server.shutdown()


def test_post_api_media_ingest_success(tmp_path, monkeypatch) -> None:
    """POST /api/media/ingest returns 200 with serialized MediaIngestResult."""
    from dataclasses import dataclass

    server, base = _start_server(tmp_path, monkeypatch)
    try:
        from local_sdk import media

        @dataclass
        class FakeMediaIngestResult:
            summary: str

        def fake_index_media(source: str, **kwargs) -> FakeMediaIngestResult:
            return FakeMediaIngestResult(summary="Summary.")

        monkeypatch.setattr(media, "index_media", fake_index_media)

        payload = {"source": str(tmp_path / "clip.mp4"), "index_path": str(tmp_path / "idx.json")}
        status, resp = _post(base, "/api/media/ingest", payload)
        assert status == 200
        data = resp
        assert data["ok"]
        assert data["result"].get("summary") == "Summary."
    finally:
        server.shutdown()


def test_post_api_media_ingest_missing_source(tmp_path, monkeypatch) -> None:
    """POST /api/media/ingest returns 400 when source is missing."""
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        from local_sdk import media

        def fake_index_media(source: str, **kwargs) -> str:
            return "idx.json"

        monkeypatch.setattr(media, "index_media", fake_index_media)

        payload = {"source": ""}
        request = urllib.request.Request(
            f"{base}/api/media/ingest",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
            assert "source is required" in exc.read().decode("utf-8")
        else:
            raise AssertionError("expected HTTP 400 for missing source")
    finally:
        server.shutdown()


def test_post_api_media_search_success(tmp_path, monkeypatch) -> None:
    """POST /api/media/search returns 200 with hits from LocalIndex.load."""
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        from pathlib import Path

        from local_sdk import index

        class FakeChunk:
            start_line = 10
            text = "sample chunk text"

        class FakeHit:
            score = 0.8
            chunk = FakeChunk()

        class FakeLocalIndex:
            @staticmethod
            def load(idx_file: Path, **kwargs):
                return FakeLocalIndex()

            def search(self, query: str, top_k: int = 5):
                return [FakeHit()]

        monkeypatch.setattr(index, "LocalIndex", FakeLocalIndex)

        # Create idx_file so idx_file.exists() is True
        idx_file = tmp_path / "idx.json"
        idx_file.write_text('{"chunks": []}')

        payload = {"query": "hello", "index_path": str(idx_file)}
        status, resp = _post(base, "/api/media/search", payload)
        assert status == 200
        data = resp
        assert data["ok"]
        assert len(data["hits"]) == 1
    finally:
        server.shutdown()


def test_post_api_media_search_missing_query(tmp_path, monkeypatch) -> None:
    """POST /api/media/search returns 400 when query is missing."""
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        from local_sdk import index

        class FakeLocalIndex:
            @staticmethod
            def load(idx_file: Path, **kwargs):
                return FakeLocalIndex()

            def search(self, query: str, top_k: int = 5):
                return []

        monkeypatch.setattr(index, "LocalIndex", FakeLocalIndex)

        payload = {"query": "", "index_path": str(tmp_path / "idx.json")}
        request = urllib.request.Request(
            f"{base}/api/media/search",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
            assert "query is required" in exc.read().decode("utf-8")
        else:
            raise AssertionError("expected HTTP 400 for missing query")
    finally:
        server.shutdown()


def test_post_api_media_search_missing_index_file(tmp_path, monkeypatch) -> None:
    """POST /api/media/search returns 400 when index file is missing."""
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        from local_sdk import index

        class FakeLocalIndex:
            @staticmethod
            def load(idx_file: Path, **kwargs):
                return FakeLocalIndex()

            def search(self, query: str, top_k: int = 5):
                return []

        monkeypatch.setattr(index, "LocalIndex", FakeLocalIndex)

        payload = {"query": "hello", "index_path": str(tmp_path / "nonexistent.json")}
        request = urllib.request.Request(
            f"{base}/api/media/search",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
            assert "index not found" in exc.read().decode("utf-8")
        else:
            raise AssertionError("expected HTTP 400 for missing index file")
    finally:
        server.shutdown()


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


def test_post_api_scan_saves_models(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        model_dir = tmp_path / "ggufs"
        model_dir.mkdir()
        (model_dir / "test-model-00001-of-00002.gguf").write_bytes(b"x")
        (model_dir / "test-model-00002-of-00002.gguf").write_bytes(b"x")
        monkeypatch.setattr(ui, "auto_model_roots", lambda: [model_dir])
        status, resp = _post(base, "/api/scan", {})
        assert status == 200
        payload = resp
        assert [s["name"] for s in payload["scanned"]] == ["test-model"]
        assert payload["saved"]
        assert any(m["name"] == "test-model" for m in payload["models"])
        assert (tmp_path / "models.json").is_file()
    finally:
        server.shutdown()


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
            json.loads(line[len("data: ") :])
            for line in raw.splitlines()
            if line.startswith("data: ")
        ]
        types = [e["type"] for e in events]
        assert types == ["step_start", "content", "content", "telemetry", "done"]
        assert events[1]["delta"] == "hi "
        assert events[-1]["answer"] == "hi there"
    finally:
        server.shutdown()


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


def test_get_api_telemetry() -> None:
    from local_sdk.ui import _collect_telemetry

    data = _collect_telemetry()
    assert "gpu" in data
    assert "ram" in data
    assert "util_pct" in data["gpu"]
    assert "pct" in data["ram"]


def test_api_critique_400_missing_url(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        status, resp = _post(base, "/api/critique", {})
        assert status == 400
        assert resp.get("error") == "url is required"
    finally:
        server.shutdown()


def test_api_critique_200_mocked(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        import importlib
        from dataclasses import dataclass
        from unittest.mock import patch

        @dataclass
        class MockResult:
            url: str
            model: str
            desktop_path: str
            mobile_path: str
            desktop_critique: str
            mobile_critique: str

        def _exec(mod):
            mod.DEFAULT_CRITIQUE_PROMPT = 'Default'
            mod.critique_ui = lambda *a, **kw: MockResult(
                'http://x.y', 'gemma4', '', '', 'ok-d', 'ok-m'
            )
            return mod

        with patch.object(importlib.util, "spec_from_file_location") as spec:
            spec.return_value.loader.exec_module.side_effect = _exec

            mock_mod = type("m", (), {"__file__": str(Path(__file__).parent)})
            spec.return_value.loader.exec_module(mock_mod)

            payload = {"url": "http://x.y", "viewport": "desktop", "focus": "hello"}
            status, resp = _post(base, "/api/critique", payload)
            assert status == 200
            assert resp['result']['desktop_critique'] == 'ok-d'
    finally:
        server.shutdown()


def test_api_voices_and_tts_endpoints(tmp_path, monkeypatch) -> None:
    server, base = _start_server(tmp_path, monkeypatch)
    try:
        with urllib.request.urlopen(f"{base}/api/voices", timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert "pikachu" in payload["voices"]

        status, err = _post(base, "/api/voice", {"text": ""})
        assert status == 400
        assert err["error"] == "text is required"

        import tempfile

        from local_sdk.voice import VoiceResult

        wav_dir = Path(tempfile.mkdtemp(prefix="ui_voice_test_"))
        wav_file = wav_dir / "pikachu.wav"
        wav_file.write_bytes(b"RIFF_TEST_WAV")

        def fake_synth(text, *, voice="pikachu", **_kw):
            return VoiceResult(text, voice, "", str(wav_file), "windows-sapi")

        monkeypatch.setattr("local_sdk.voice.synthesize_speech", fake_synth)
        status, ok = _post(base, "/api/voice", {"text": "Hello", "voice": "pikachu"})
        assert status == 200
        assert ok["ok"] is True
        assert ok["result"]["backend"] == "windows-sapi"

        with urllib.request.urlopen(f"{base}{ok['audio_url']}", timeout=5) as audio_resp:
            assert audio_resp.status == 200
            assert audio_resp.read() == b"RIFF_TEST_WAV"
    finally:
        server.shutdown()
        server.server_close()


class TestOpenPreferredBrowser:
    """Unit tests for _open_preferred_browser()."""

    def test_open_preferred_browser_exists(self) -> None:
        """_open_preferred_browser is exported from ui module."""
        assert hasattr(ui, "_open_preferred_browser")
        assert callable(ui._open_preferred_browser)

    def test_open_preferred_browser_with_none_url(self, monkeypatch) -> None:
        """_open_preferred_browser handles None URL gracefully."""
        monkeypatch.setenv("DISPLAY", ":0")  # Mock Linux display
        ui._open_preferred_browser(None)  # Should not raise

    def test_open_preferred_browser_with_empty_string(self) -> None:
        """_open_preferred_browser handles empty string URL gracefully."""
        ui._open_preferred_browser("")  # Should not raise

    def test_open_preferred_browser_falls_back_to_webbrowser(self, monkeypatch) -> None:
        """_open_preferred_browser falls back to webbrowser.open() if no preferred browser found."""
        from unittest.mock import patch

        # Mock all platform checks to fail, forcing fallback to webbrowser
        # Note: pathlib.Path.exists returns False, so no subprocess.Popen is called
        # The function falls through to webbrowser.open()
        with patch("shutil.which", return_value=None):
            with patch("pathlib.Path.exists", return_value=False):
                with patch("local_sdk.ui.webbrowser.open") as mock_webbrowser:
                    ui._open_preferred_browser("http://test:8090/")
                    assert mock_webbrowser.call_count == 1  # noqa: E501

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows-only path test")
    def test_open_preferred_browser_windows_finds_chrome(self, monkeypatch) -> None:
        """On Windows, _open_preferred_browser finds Chrome if available."""
        from pathlib import Path
        from unittest.mock import patch

        # Mock Windows paths to exist
        mock_chrome_path = Path("C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe")
        mock_pf = Path("C:\\Program Files")

        with patch("sys.platform", "win32"):
            with patch("shutil.which", return_value=None):  # Windows doesn't use shutil.which
                with patch("pathlib.Path.exists"):
                    # First 3 calls check Brave paths (pf, pf_x86, la), then Chrome paths
                    call_count = 0

                    def mock_path_exists_side(self):
                        nonlocal call_count
                        call_count += 1
                        # Calls 1-3 check Brave paths
                        if call_count <= 3:
                            # Check Brave paths - assume they don't exist
                            return False
                        # Calls 4-5 check Chrome paths
                        chrome_pf_path = mock_pf / "Google" / "Chrome" / "Application" / "chrome.exe"  # noqa: E501
                        chrome_pf_path_str = str(chrome_pf_path)
                        if call_count == 4 and str(self) == chrome_pf_path_str:
                            return True
                        if call_count == 5:  # pf_x86 Chrome path
                            return False
                        return False

                    with patch("pathlib.Path.exists", mock_path_exists_side):
                        with patch("subprocess.Popen") as mock_popen:
                            ui._open_preferred_browser("http://test:8090/")
                            # Should have called Popen with the Chrome path
                            assert mock_popen.called
                            first_call = mock_popen.call_args_list[0]
                            # Verify it was called with Chrome path
                            assert first_call[0][0][0] == str(mock_chrome_path)
                            assert first_call[0][0][1] == "http://test:8090/"

    def test_open_preferred_browser_macos_finds_brave(self, monkeypatch) -> None:
        """On macOS, _open_preferred_browser finds Brave if available."""
        from pathlib import Path
        from unittest.mock import patch

        mock_brave_path = Path("/Applications/Brave Browser.app")

        with patch("sys.platform", "darwin"):
            with patch("pathlib.Path.exists"):
                # First call checks Brave, should exist
                call_count = 0

                def mock_path_exists_side(self):
                    nonlocal call_count
                    call_count += 1
                    # First call is Brave
                    if call_count == 1:
                        return str(self) == str(mock_brave_path)
                    return False

                with patch("pathlib.Path.exists", mock_path_exists_side):
                    with patch("subprocess.Popen") as mock_popen:
                        ui._open_preferred_browser("http://test:8090/")
                        # Should have called Popen with ["open", "-a", brave_path, url]
                        assert mock_popen.called
                        first_call = mock_popen.call_args_list[0]
                        # Verify args: ["open", "-a", brave_path, url]
                        assert first_call[0][0][0] == "open"
                        assert first_call[0][0][1] == "-a"
                        assert first_call[0][0][2] == str(mock_brave_path)
                        assert first_call[0][0][3] == "http://test:8090/"

    def test_open_preferred_browser_linux_finds_brave(self, monkeypatch) -> None:
        """On Linux, _open_preferred_browser finds brave-browser if available."""
        from unittest.mock import patch

        with patch("sys.platform", "linux"):
            with patch("shutil.which"):
                # First call returns brave-browser, subsequent calls return None
                call_count = 0

                def mock_which_side(exe):
                    nonlocal call_count
                    call_count += 1
                    # First call is brave-browser
                    if call_count == 1 and exe == "brave-browser":
                        return "/usr/bin/brave-browser"
                    return None

                with patch("shutil.which", mock_which_side):
                    with patch("subprocess.Popen") as mock_popen:
                        ui._open_preferred_browser("http://test:8090/")
                        # Should have called Popen with [brave_browser_path, url]
                        assert mock_popen.called
                        first_call = mock_popen.call_args_list[0]
                        # Verify it was called with brave-browser path
                        assert first_call[0][0][0] == "/usr/bin/brave-browser"
                        assert first_call[0][0][1] == "http://test:8090/"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows-only path test")
    def test_open_preferred_browser_windows_prefers_brave_over_chrome(self, monkeypatch) -> None:
        """On Windows, Brave is tried before Chrome."""
        from pathlib import Path
        from unittest.mock import patch

        mock_brave_path = Path("C:\\Program Files\\BraveSoftware\\Brave-Browser\\brave.exe")
        mock_chrome_path = Path("C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe")

        with patch("sys.platform", "win32"):
            with patch("shutil.which", return_value=None):
                with patch("pathlib.Path.exists"):
                    # First few calls check Brave paths (3), then Chrome paths (2)
                    call_count = 0

                    def mock_path_exists_side(self):
                        nonlocal call_count
                        call_count += 1
                        # First 3 calls check Brave paths
                        if call_count <= 3:
                            return str(self) == str(mock_brave_path)
                        # Next 2 calls check Chrome paths
                        if call_count == 4 and str(self) == str(mock_chrome_path):
                            return True
                        return False

                    with patch("pathlib.Path.exists", mock_path_exists_side):
                        with patch("subprocess.Popen") as mock_popen:
                            ui._open_preferred_browser("http://test:8090/")
                            # Should have called Popen with Brave path first
                            assert mock_popen.called
                            first_call = mock_popen.call_args_list[0]
                            # Verify it was called with Brave path
                            assert first_call[0][0][0] == str(mock_brave_path)
                            assert first_call[0][0][1] == "http://test:8090/"

    def test_open_preferred_browser_linux_falls_back_to_webbrowser(self, monkeypatch) -> None:
        """On Linux, _open_preferred_browser falls back to webbrowser.open() if no browser found."""
        from unittest.mock import patch

        with patch("sys.platform", "linux"):
            with patch("shutil.which", return_value=None):
                # All paths return None from shutil.which, so no subprocess.Popen is called
                # The function falls through to webbrowser.open()
                with patch("local_sdk.ui.webbrowser.open") as mock_webbrowser:
                    ui._open_preferred_browser("http://test:8090/")
                    mock_webbrowser.assert_called_once()

def test_stage_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(ui.DashboardHandler, "_stage_dir", lambda self: tmp_path)
    (tmp_path / "history").mkdir(exist_ok=True)
    srv = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *a, **kw: ui.DashboardHandler(*a, client=FakeClient(), **kw),
    )
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        st, data = _post(
            f"http://127.0.0.1:{port}", "/api/stage",
            {"name": "latest.txt", "content": "big payload"},
        )
        assert st == 200 and data["bytes"] == 11
        res = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stage?name=latest.txt").read())
        assert res["content"] == "big payload"
    finally:
        srv.shutdown()
