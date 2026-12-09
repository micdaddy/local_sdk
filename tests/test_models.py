import pytest

from local_sdk.models import UnknownModel, get_model, list_models, route


def test_registry_contains_expected_models():
    names = {spec.name for spec in list_models()}
    assert names == {
        "qwen4",
        "qwen4-think",
        "gemma4",
        "qwen3.5-9b",
        "qwen3-8b",
    }


def test_aliases_resolve():
    assert get_model("qwen-4").name == "qwen4"
    assert get_model("qwen3").name == "qwen3-8b"


def test_unknown_model_raises():
    with pytest.raises(UnknownModel):
        get_model("llama99")


def test_reasoning_flag():
    assert get_model("qwen4-think").reasoning is True
    assert get_model("gemma4").reasoning is False


def test_route_prefers_reasoning():
    assert route("chat", prefer_reasoning=True).name == "qwen4-think"


def test_route_falls_back():
    assert route("nonexistent-tag").name == "qwen4"


def test_route_gemma4_fast_and_vision() -> None:
    assert route("fast").name == "gemma4"
    assert route("vision").name == "gemma4"
