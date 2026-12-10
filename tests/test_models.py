import pytest

from local_sdk.models import UnknownModel, get_model, list_models, route


def test_registry_contains_expected_models() -> None:
    names = {spec.name for spec in list_models()}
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
