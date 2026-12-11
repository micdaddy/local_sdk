import pytest

from local_sdk.models import UnknownModel, get_model, list_models, route


def test_registry_contains_expected_models(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    from local_sdk import models as mod

    monkeypatch.chdir(tmp_path)  # type: ignore[arg-type]
    monkeypatch.delenv("LOCAL_SDK_MODELS_FILE", raising=False)
    builtin = {
        "qwen4",
        "qwen4-think",
        "gemma4",
        "qwen3.5-9b",
        "qwen3-8b",
        "qwen4-full",
        "qwen-coder",
        "deepseek-r1",
        "phi4-mini",
    }
    saved = dict(mod._REGISTRY)
    try:
        for k in list(mod._REGISTRY):
            if k not in builtin:
                mod.unregister_model(k)
        names = {spec.name for spec in list_models()}
    finally:
        mod._REGISTRY.clear()
        mod._REGISTRY.update(saved)
    assert names == {
        "qwen4",
        "qwen4-think",
        "gemma4",
        "qwen3.5-9b",
        "qwen3-8b",
        "qwen4-full",
        "qwen-coder",
        "deepseek-r1",
        "phi4-mini",
    }


def test_aliases_resolve() -> None:
    assert get_model("qwen-4").name == "qwen4"
    assert get_model("qwen3").name == "qwen3-8b"
    assert get_model("qwen4-large").name == "qwen4-full"
    assert get_model("qwen2.5-coder").name == "qwen-coder"
    assert get_model("r1").name == "deepseek-r1"
    assert get_model("gemma3-4b").name == "phi4-mini"


def test_unknown_model_raises() -> None:
    with pytest.raises(UnknownModel):
        get_model("llama99")


def test_reasoning_flag() -> None:
    assert get_model("qwen4-think").reasoning is True
    assert get_model("qwen4-full").reasoning is True
    assert get_model("deepseek-r1").reasoning is True
    assert get_model("gemma4").reasoning is False
    assert get_model("qwen-coder").reasoning is False


def test_route_prefers_reasoning() -> None:
    assert route("chat", prefer_reasoning=True).name == "qwen4-think"


def test_route_falls_back() -> None:
    assert route("nonexistent-tag").name == "qwen4"


def test_route_gemma4_fast_and_vision() -> None:
    assert route("fast").name == "gemma4"
    assert route("vision").name == "gemma4"


def test_route_specialized_models() -> None:
    assert route("heavy").name == "qwen4-full"
    assert route("code").name == "qwen-coder"
    assert route("critic").name == "deepseek-r1"
    assert route("fast", prefer_small=True).name == "phi4-mini"
    assert route("small").name == "qwen3.5-9b"


def test_plug_and_play_json_and_discovery(
    tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import json

    from local_sdk.models import discover_models, load_models_file, unregister_model

    cfg = tmp_path / "models.json"  # type: ignore[operator]
    cfg.write_text(
        json.dumps(
            [{"name": "qwen5-test", "aliases": ["q5"], "tags": ["code"], "supports_tools": False}]
        ),
        encoding="utf-8",
    )
    try:
        loaded = load_models_file(cfg)
        assert len(loaded) == 1 and get_model("q5").name == "qwen5-test"
        assert route("code", require_tools=True).name == "qwen-coder"

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        monkeypatch.setattr(
            "urllib.request.urlopen",
            lambda url, timeout=2.0: _FakeResp(b'{"data": [{"id": "new-model-think"}]}'),
        )
        found = discover_models()
        assert [m.name for m in found] == ["new-model-think"]
        assert get_model("new-model-think").reasoning is True
    finally:
        unregister_model("qwen5-test")
        unregister_model("new-model-think")


def test_scan_model_paths_collapses_shards_and_skips_cache(
    tmp_path: pytest.TempPathFactory,
) -> None:
    import os
    from pathlib import Path
    from unittest.mock import patch

    from local_sdk.models import scan_model_paths, unregister_model

    root = Path(str(tmp_path))
    model_dir = root / "IsolatedScan-35B-BF16-GGUF" / "IsolatedScan-35B-bf16-Think-Think"
    model_dir.mkdir(parents=True)
    for i in range(1, 5):
        (model_dir / f"IsolatedScan-35B-bf16-Think-Think-0000{i}-of-00004.gguf").write_bytes(b"gguf")
    (model_dir / "mmproj-model-f16.gguf").write_bytes(b"gguf")
    cache_dir = root / "IsolatedScan-35B-BF16-GGUF" / ".cache"
    cache_dir.mkdir()
    (cache_dir / "ignored.gguf").write_bytes(b"gguf")

    try:
        with patch.dict(os.environ, {"LOCAL_SDK_MODELS_FILE": str(root / "empty_models.json")}):
            found = scan_model_paths([root])
        assert [m.name for m in found] == ["IsolatedScan-35B-bf16-Think-Think"]
        assert "heavy" in found[0].tags and found[0].reasoning is True
        assert get_model("qwen4-35b-a3b-bf16").name == "IsolatedScan-35B-bf16-Think-Think"
    finally:
        unregister_model("IsolatedScan-35B-bf16-Think-Think")
