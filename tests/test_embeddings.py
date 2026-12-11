"""Offline unit tests for embeddings, cosine similarity and the embed CLI."""

import json

import pytest

from local_sdk import EmbeddingResult, cosine_similarity
from local_sdk import __main__ as cli
from local_sdk.client import AsyncClient, Client, ClientError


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
def embed_captured(monkeypatch):
    """Record the request the client builds and return a canned embeddings reply."""
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data.decode("utf-8"))
        seen["timeout"] = timeout
        return FakeResponse(
            {
                "model": "qwen4",
                "data": [
                    {"index": 0, "embedding": [0.1, 0.2, 0.3]},
                    {"index": 1, "embedding": [0.4, 0.5, 0.6]},
                ],
                "usage": {"prompt_tokens": 5, "total_tokens": 5},
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return seen


# -- cosine_similarity -------------------------------------------------


def test_cosine_similarity_identical_vectors():
    assert cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)


def test_cosine_similarity_orthogonal_vectors():
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_cosine_similarity_opposite_vectors():
    assert cosine_similarity([1.0, 1.0], [-1.0, -1.0]) == pytest.approx(-1.0)


def test_cosine_similarity_known_value():
    # dot=3, |a|=5, |b|=1 -> 0.6
    value = cosine_similarity([3.0, 4.0], [1.0, 0.0])
    assert value == pytest.approx(3.0 / 5.0)


def test_cosine_similarity_rejects_empty_vectors():
    with pytest.raises(ValueError):
        cosine_similarity([], [1.0])
    with pytest.raises(ValueError):
        cosine_similarity([1.0], [])


def test_cosine_similarity_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        cosine_similarity([1.0, 2.0], [1.0])


def test_cosine_similarity_rejects_zero_vectors():
    with pytest.raises(ValueError):
        cosine_similarity([0.0, 0.0], [1.0, 1.0])


# -- EmbeddingResult ---------------------------------------------------


def test_embedding_result_defaults():
    result = EmbeddingResult()
    assert result.embeddings == []
    assert result.model == ""
    assert result.usage == {}
    assert result.raw == {}


def test_embedding_result_holds_vectors():
    result = EmbeddingResult(embeddings=[[0.1, 0.2]], model="m", usage={"a": 1}, raw={"b": 2})
    assert result.embeddings == [[0.1, 0.2]]
    assert result.model == "m"
    assert result.usage == {"a": 1}
    assert result.raw == {"b": 2}


# -- Client.embed ------------------------------------------------------


def test_embed_targets_embeddings_endpoint(embed_captured):
    client = Client()
    result = client.embed("hello")

    assert embed_captured["url"] == "http://localhost:8080/v1/embeddings"
    assert embed_captured["body"]["input"] == "hello"
    assert result.model == "qwen4"
    assert result.embeddings == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    assert result.usage == {"prompt_tokens": 5, "total_tokens": 5}
    assert result.raw["model"] == "qwen4"


def test_embed_accepts_batch_input(embed_captured):
    client = Client()
    client.embed(["a", "b"])

    assert embed_captured["body"]["input"] == ["a", "b"]


def test_embed_passes_explicit_model(embed_captured):
    client = Client()
    client.embed("hi", model="gemma4")

    assert embed_captured["body"]["model"] == "gemma4"


def test_embed_forwards_extra_kwargs(embed_captured):
    client = Client()
    client.embed("hi", encoding="float")

    assert embed_captured["body"]["encoding"] == "float"


def test_embed_orders_by_index(monkeypatch):
    def fake_urlopen(request, timeout=None):
        return FakeResponse(
            {
                "model": "m",
                "data": [
                    {"index": 1, "embedding": [2.0]},
                    {"index": 0, "embedding": [1.0]},
                ],
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = Client().embed(["x", "y"])
    assert result.embeddings == [[1.0], [2.0]]


def test_embed_wraps_transport_errors(monkeypatch):
    import urllib.error

    def boom(request, timeout=None):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    with pytest.raises(ClientError):
        Client().embed("hi")


# -- AsyncClient.embed -------------------------------------------------


def test_async_embed_returns_embedding_result(embed_captured):
    import asyncio

    client = AsyncClient()
    result = asyncio.run(client.embed("hello"))

    assert embed_captured["url"] == "http://localhost:8080/v1/embeddings"
    assert result.embeddings == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    assert result.model == "qwen4"


def test_async_embed_passes_model_and_extras(embed_captured):
    import asyncio

    client = AsyncClient()
    asyncio.run(client.embed("hi", model="gemma4", dimensions=128))

    assert embed_captured["body"]["model"] == "gemma4"
    assert embed_captured["body"]["dimensions"] == 128


# -- CLI embed ---------------------------------------------------------


def test_cli_embed_prints_dimensions_and_preview(monkeypatch, capsys):
    monkeypatch.setattr(
        Client,
        "embed",
        lambda self, text, model=None, **kw: EmbeddingResult(
            embeddings=[[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]],
            model="qwen4",
            raw={"model": "qwen4"},
        ),
    )
    code = cli.main(["embed", "hello", "--model", "qwen4"])
    out = capsys.readouterr().out
    assert code == 0
    assert "dimensions=9" in out
    assert "0.1000" in out
    assert "..." in out


def test_cli_embed_json_outputs_full_payload(monkeypatch, capsys):
    raw = {"model": "qwen4", "data": [{"index": 0, "embedding": [0.1, 0.2]}]}

    monkeypatch.setattr(
        Client,
        "embed",
        lambda self, text, model=None, **kw: EmbeddingResult(
            embeddings=[[0.1, 0.2]], model="qwen4", raw=raw
        ),
    )
    code = cli.main(["embed", "hello", "--json"])
    out = capsys.readouterr().out
    assert code == 0
    assert json.loads(out) == raw


def test_cli_embed_handles_client_error(monkeypatch, capsys):
    def boom(self, text, model=None, **kw):
        raise ClientError("connection refused")

    monkeypatch.setattr(Client, "embed", boom)
    code = cli.main(["embed", "hello"])
    assert code == 1
    assert "error: connection refused" in capsys.readouterr().err