"""Failover tests for multi base-URL clients.

Transport is faked with ``monkeypatch`` on ``urllib.request.urlopen`` so no
running server is required, matching the convention used by the other tests.
Coroutines are driven with ``asyncio.run()`` so no pytest-asyncio plugin is
needed either.
"""

import asyncio
import json
import urllib.error
from typing import Any, List

import pytest

from local_sdk.client import (
    DEFAULT_BASE_URL,
    AsyncClient,
    Client,
    HTTPError,
)

PRIMARY = "http://primary.test/v1"
BACKUP = "http://backup.test/v1"
THIRD = "http://third.test/v1"


# -- transport fakes --------------------------------------------------


class FakeResponse:
    """Minimal stand-in for the object ``urllib.request.urlopen`` returns."""

    def __init__(self, payload: Any) -> None:
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._payload

    def close(self) -> None:
        pass

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        pass


class FakeStreamResponse:
    """Replays canned SSE lines like a streaming ``urlopen`` response."""

    def __init__(self, lines: List[bytes]) -> None:
        self._lines = list(lines)

    def __iter__(self):
        return iter(self._lines)

    def close(self) -> None:
        pass

    def __enter__(self) -> "FakeStreamResponse":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        pass


def make_http_error(status: int, body: str = "boom") -> urllib.error.HTTPError:
    """Build a ``urllib`` HTTPError whose ``read()`` returns *body*."""
    exc = urllib.error.HTTPError("http://x", status, "err", {}, None)
    exc.read = lambda: body.encode("utf-8")
    return exc


def url_error(reason: str = "connection refused") -> urllib.error.URLError:
    """Build a ``urllib`` URLError raised for an unreachable host."""
    return urllib.error.URLError(ConnectionRefusedError(reason))


def scripted_urlopen(monkeypatch, script):
    """Patch ``urlopen`` to walk *script* (exceptions or responses) in order.

    Returns the list of request URLs seen so far.
    """
    calls: List[str] = []

    def fake_urlopen(request, timeout=None):
        calls.append(request.full_url)
        outcome = script[len(calls) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return calls


# -- Client.failover ---------------------------------------------------


def test_primary_success(monkeypatch):
    """A healthy primary answers without touching the backup."""
    calls = scripted_urlopen(
        monkeypatch,
        [FakeResponse({"choices": [{"message": {"content": "ok"}}]})],
    )
    client = Client(base_urls=[PRIMARY, BACKUP])

    result = client.chat([{"role": "user", "content": "hi"}])

    assert result.content == "ok"
    assert calls == [f"{PRIMARY}/chat/completions"]
    assert client.active_base_url == PRIMARY
    assert client.base_urls == (PRIMARY, BACKUP)


def test_failover_on_connection_error(monkeypatch):
    """URLError on the primary fails over to the backup."""
    calls = scripted_urlopen(
        monkeypatch,
        [
            url_error(),
            FakeResponse({"choices": [{"message": {"content": "backup ok"}}]}),
        ],
    )
    client = Client(base_urls=[PRIMARY, BACKUP])

    result = client.chat([{"role": "user", "content": "hi"}])

    assert result.content == "backup ok"
    assert calls == [f"{PRIMARY}/chat/completions", f"{BACKUP}/chat/completions"]
    assert client.active_base_url == BACKUP


def test_failover_on_503(monkeypatch):
    """HTTP 503 on the primary fails over to the backup."""
    calls = scripted_urlopen(
        monkeypatch,
        [
            make_http_error(503, "unavailable"),
            FakeResponse({"choices": [{"message": {"content": "ok"}}]}),
        ],
    )
    client = Client(base_urls=[PRIMARY, BACKUP])

    result = client.chat([{"role": "user", "content": "hi"}])

    assert result.content == "ok"
    assert calls == [f"{PRIMARY}/chat/completions", f"{BACKUP}/chat/completions"]
    assert client.active_base_url == BACKUP


def test_no_failover_on_400(monkeypatch):
    """HTTP 400 is a client error and must not trigger failover."""
    calls = scripted_urlopen(monkeypatch, [make_http_error(400, "bad request")])
    client = Client(base_urls=[PRIMARY, BACKUP])

    with pytest.raises(HTTPError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])

    assert excinfo.value.status == 400
    assert calls == [f"{PRIMARY}/chat/completions"]
    assert client.active_base_url == PRIMARY


def test_no_failover_on_401(monkeypatch):
    """HTTP 401 is a client error and must not trigger failover."""
    calls = scripted_urlopen(monkeypatch, [make_http_error(401, "unauthorized")])
    client = Client(base_urls=[PRIMARY, BACKUP])

    with pytest.raises(HTTPError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])

    assert excinfo.value.status == 401
    assert calls == [f"{PRIMARY}/chat/completions"]


def test_all_urls_exhausted_raises_last_error(monkeypatch):
    """When every URL fails transiently, the last error surfaces."""
    calls = scripted_urlopen(
        monkeypatch,
        [url_error("refused"), make_http_error(504, "gateway timeout")],
    )
    client = Client(base_urls=[PRIMARY, BACKUP])

    with pytest.raises(HTTPError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])

    assert excinfo.value.status == 504
    assert len(calls) == 2


def test_stream_failover(monkeypatch):
    """Streaming requests fail over on a transient primary failure."""
    lines = [
        b'data: {"choices": [{"delta": {"content": "ok"}}]}',
        b"data: [DONE]",
    ]
    calls = scripted_urlopen(monkeypatch, [url_error(), FakeStreamResponse(lines)])
    client = Client(base_urls=[PRIMARY, BACKUP])

    deltas = [content for content, _ in client.stream("hi")]

    assert deltas == ["ok"]
    assert calls == [f"{PRIMARY}/chat/completions", f"{BACKUP}/chat/completions"]
    assert client.active_base_url == BACKUP


# -- base URL resolution ------------------------------------------------


def test_env_base_urls_parsing(monkeypatch):
    """LOCAL_SDK_BASE_URLS is split on commas, stripped and deduplicated."""
    monkeypatch.setenv("LOCAL_SDK_BASE_URLS", f" {PRIMARY} , {BACKUP} ,, {PRIMARY} ")
    client = Client()

    assert client.base_urls == (PRIMARY, BACKUP)
    assert client.active_base_url == PRIMARY


def test_env_single_base_url_fallback(monkeypatch):
    """LOCAL_SDK_BASE_URL still works when the plural variable is absent."""
    monkeypatch.delenv("LOCAL_SDK_BASE_URLS", raising=False)
    monkeypatch.setenv("LOCAL_SDK_BASE_URL", BACKUP)
    client = Client()

    assert client.base_urls == (BACKUP,)


def test_default_base_url(monkeypatch):
    """Without any configuration the localhost default is used."""
    monkeypatch.delenv("LOCAL_SDK_BASE_URLS", raising=False)
    monkeypatch.delenv("LOCAL_SDK_BASE_URL", raising=False)
    client = Client()

    assert client.base_urls == (DEFAULT_BASE_URL,)


def test_explicit_base_url_wins_over_env(monkeypatch):
    """An explicit base_url argument takes precedence over the environment."""
    monkeypatch.setenv("LOCAL_SDK_BASE_URLS", f"{PRIMARY},{BACKUP}")
    client = Client(base_url=THIRD)

    assert client.base_urls == (THIRD,)


def test_explicit_base_urls_wins_over_env(monkeypatch):
    """An explicit base_urls argument takes precedence over the environment."""
    monkeypatch.setenv("LOCAL_SDK_BASE_URLS", f"{PRIMARY},{BACKUP}")
    client = Client(base_urls=[THIRD])

    assert client.base_urls == (THIRD,)


# -- AsyncClient ---------------------------------------------------------


def test_async_client_failover(monkeypatch):
    """AsyncClient inherits the failover behaviour from the shared base."""
    calls = scripted_urlopen(
        monkeypatch,
        [
            url_error(),
            FakeResponse({"choices": [{"message": {"content": "async ok"}}]}),
        ],
    )

    async def run():
        async with AsyncClient(base_urls=[PRIMARY, BACKUP]) as client:
            result = await client.complete("hi")
            return result, client.active_base_url

    result, active = asyncio.run(run())

    assert result.content == "async ok"
    assert calls == [f"{PRIMARY}/chat/completions", f"{BACKUP}/chat/completions"]
    assert active == BACKUP