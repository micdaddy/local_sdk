import json

import pytest
from pydantic import BaseModel

from local_sdk.client import Client, ClientError, HTTPError, StructuredOutputError


class FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def captured(monkeypatch):
    """Record the request the client builds and return a canned response."""
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data.decode("utf-8"))
        seen["timeout"] = timeout
        return FakeResponse(
            {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return seen


def test_chat_targets_local_server(captured):
    client = Client()
    client.chat([{"role": "user", "content": "hi"}], model="gemma4")

    assert captured["url"] == "http://localhost:8080/v1/chat/completions"
    assert captured["body"]["model"] == "gemma4"
    assert captured["body"]["max_tokens"] == 4096


def test_default_model_is_used(captured):
    client = Client()
    client.chat([{"role": "user", "content": "hi"}])

    assert captured["body"]["model"] == "qwen4"


def test_explicit_params_override_defaults(captured):
    client = Client()
    client.chat(
        [{"role": "user", "content": "hi"}],
        model="qwen4-think",
        max_tokens=128,
        temperature=0.0,
    )

    assert captured["body"]["max_tokens"] == 128
    assert captured["body"]["temperature"] == 0.0


def test_complete_wraps_prompt(captured):
    client = Client()
    client.complete("hello", model="qwen3-8b", system="be brief")

    assert captured["body"]["messages"] == [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hello"},
    ]


def test_api_key_header(captured, monkeypatch):
    client = Client(api_key="local-token")
    client.chat([{"role": "user", "content": "hi"}])

    assert client._headers()["Authorization"] == "Bearer local-token"


def test_unreachable_server_raises(monkeypatch):
    def boom(request, timeout=None):
        raise ClientError("cannot reach")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    with pytest.raises(ClientError):
        Client().chat([{"role": "user", "content": "hi"}])


def test_chat_returns_chat_result(captured):
    client = Client()
    result = client.chat([{"role": "user", "content": "hi"}])

    assert result.content == "ok"
    assert result.reasoning == ""
    assert result.model == ""


def test_chat_extracts_reasoning_content(monkeypatch):
    def fake_urlopen(request, timeout=None):
        return FakeResponse(
            {
                "model": "qwen4-think",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "final answer",
                            "reasoning_content": "thinking hard",
                        }
                    }
                ],
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = Client().chat([{"role": "user", "content": "hi"}])

    assert result.content == "final answer"
    assert result.reasoning == "thinking hard"
    assert result.model == "qwen4-think"


def test_stream_yields_content_and_reasoning(monkeypatch):
    class FakeStreamResponse:
        def __init__(self):
            self._lines = [
                b'data: {"choices":[{"delta":{"content":"hello","reasoning_content":"think"}}]}',
                b'data: {"choices":[{"delta":{"content":" world"}}]}',
                b"data: [DONE]",
            ]

        def __iter__(self):
            return iter(self._lines)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeStreamResponse())
    chunks = list(Client().stream("hi"))

    assert chunks == [
        ("hello", "think"),
        (" world", ""),
    ]


def test_stream_collects_reasoning(monkeypatch):
    class FakeStreamResponse:
        def __init__(self):
            self._lines = [
                b'data: {"choices":[{"delta":{"reasoning_content":"let me think"}}]}',
                b'data: {"choices":[{"delta":{"content":"42"}}]}',
                b"data: [DONE]",
            ]

        def __iter__(self):
            return iter(self._lines)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: FakeStreamResponse())
    result = Client().chat(
        [{"role": "user", "content": "hi"}],
        stream=True,
    )

    assert result.content == "42"
    assert result.reasoning == "let me think"


class Answer(BaseModel):
    text: str
    confidence: float


def test_structured_returns_validated_instance(captured, monkeypatch):
    """Test that structured() returns a validated Pydantic model instance."""
    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResponse(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"text": "hello", "confidence": 0.95}',
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    client = Client()
    result = client.structured("greet", Answer)

    assert isinstance(result, Answer)
    assert result.text == "hello"
    assert result.confidence == 0.95


def test_structured_passes_response_format(captured, monkeypatch):
    """Test that structured() includes response_format in the request."""
    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResponse(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"text": "hi", "confidence": 0.5}',
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    client = Client()
    client.structured("test", Answer)

    assert "response_format" in captured["body"]
    assert captured["body"]["response_format"]["type"] == "json_schema"
    assert captured["body"]["response_format"]["json_schema"]["name"] == "Answer"
    assert "schema" in captured["body"]["response_format"]["json_schema"]


def test_structured_raises_on_invalid_json(monkeypatch):
    """Test that structured() raises StructuredOutputError for invalid JSON."""
    def fake_urlopen(request, timeout=None):
        return FakeResponse(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "not valid json",
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    client = Client()
    with pytest.raises(StructuredOutputError, match="invalid JSON"):
        client.structured("test", Answer)


def test_structured_raises_on_validation_error(monkeypatch):
    """Test that structured() raises StructuredOutputError for schema mismatch."""
    def fake_urlopen(request, timeout=None):
        return FakeResponse(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"text": "hello"}',  # missing confidence
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    client = Client()
    with pytest.raises(StructuredOutputError, match="did not match Answer"):
        client.structured("test", Answer)
