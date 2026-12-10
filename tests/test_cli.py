"""Offline unit tests for ``python -m local_sdk``."""

from local_sdk import __main__ as cli
from local_sdk.client import Client, ClientError


def test_cli_health_ok(monkeypatch, capsys) -> None:
    monkeypatch.setattr(Client, "health", lambda self: True)
    code = cli.main(["--base-url", "http://100.64.0", "health"])
    assert code == 0
    assert "http://100.64.0: ok" in capsys.readouterr().out


def test_cli_models_lists_live_and_registry(monkeypatch, capsys) -> None:
    monkeypatch.setattr(Client, "list_models", lambda self: [{"id": "qwen4"}, {"id": "gemma4"}])
    code = cli.main(["models"])
    out = capsys.readouterr().out
    assert code == 0
    assert "Server models: qwen4, gemma4" in out
    assert "gemma4 (chat, general, fast, vision)" in out


def test_cli_chat_streams_output(monkeypatch, capsys) -> None:
    monkeypatch.setattr(Client, "stream", lambda self, prompt, **kw: iter(["Hello", " world"]))
    code = cli.main(["chat", "hi", "--model", "gemma4"])
    assert code == 0
    assert capsys.readouterr().out.strip() == "Hello world"


def test_cli_handles_client_error(monkeypatch, capsys) -> None:
    def boom(self):
        raise ClientError("connection refused")

    monkeypatch.setattr(Client, "health", boom)
    code = cli.main(["health"])
    assert code == 1
    assert "error: connection refused" in capsys.readouterr().err


def test_cli_add_model_and_discover(tmp_path: object, monkeypatch: object, capsys: object) -> None:
    import io
    from pathlib import Path

    from local_sdk.__main__ import main
    from local_sdk.models import get_model, unregister_model

    cfg = Path(str(tmp_path)) / "models.json"
    try:
        rc = main(
            [
                "add-model",
                "qwen4.5-cli",
                "--aliases",
                "q45",
                "--tags",
                "chat,code",
                "--file",
                str(cfg),
            ]
        )
        assert rc == 0 and get_model("q45").name == "qwen4.5-cli"

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        monkeypatch.setattr(
            "urllib.request.urlopen",
            lambda u, timeout=2.0: _Resp(b'{"data": [{"id": "auto-disc-1"}]}'),
        )  # type: ignore[attr-defined]
        rc2 = main(["discover", "--save", "--file", str(cfg)])
        assert rc2 == 0 and get_model("auto-disc-1").name == "auto-disc-1"
    finally:
        unregister_model("qwen4.5-cli")
        unregister_model("auto-disc-1")
