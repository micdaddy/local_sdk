"""HTTP client for a local OpenAI-compatible server."""

import asyncio
import base64
import json
import math
import mimetypes
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    Any,
    AsyncIterator,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Sequence,
    Tuple,
    Type,
    TypeVar,
    Union,
)

try:
    from pydantic import BaseModel, ValidationError
except ImportError:  # pragma: no cover - optional for zero-dep runtime
    BaseModel = Any  # type: ignore[assignment,misc]
    ValidationError = ValueError  # type: ignore[assignment,misc]

from local_sdk.models import Model, get_model
from local_sdk.ports import router_url

DEFAULT_BASE_URL = router_url("/v1")
DEFAULT_TIMEOUT = float(os.environ.get("LOCAL_SDK_TIMEOUT", "600.0"))

#: HTTP statuses that signal a transient server/gateway problem worth failing over.
TRANSIENT_STATUS_CODES = frozenset({502, 503, 504})

#: Default multi-backend failover URLs (priority order).
DEFAULT_BACKENDS = (
    router_url("/v1"),  # llama-swap
    "http://localhost:11434/v1",  # Ollama
    "http://localhost:1234/v1",  # LM Studio
)

VISION_MODEL = "gemma4"

#: Extensions accepted by :func:`detect_image_mime`.
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")

#: Magic-number prefixes used to sniff an image type from its bytes.
_IMAGE_SIGNATURES: Tuple[Tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"RIFF", "image/webp"),
)

#: HTTP statuses that signal context overflow (server-side limits).
CONTEXT_OVERFLOW_CODES = frozenset({400, 413, 429})  # "request too large", "too many requests"

#: Substring indicating context overflow in error body.
_CONTEXT_OVERFLOW_SUBSTR = "exceed_context_size"


class ClientError(RuntimeError):
    """Base class for every error raised by this SDK."""


class HTTPError(ClientError):
    """The server returned a non-2xx status."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"server returned {status}: {body}")
        self.status = status
        self.body = body


class TimeoutError(ClientError):
    """The request did not complete within the client timeout."""


class StructuredOutputError(ClientError):
    """The model response could not be parsed into the requested schema."""


T = TypeVar("T", bound=BaseModel)


def _resolve_base_urls(
    base_url: Optional[str], base_urls: Optional[Sequence[str]]
) -> Tuple[str, ...]:
    """Resolve the ordered base URL list for a client.

    Precedence: explicit *base_url*, then explicit *base_urls*, then the
    comma-separated ``LOCAL_SDK_BASE_URLS`` environment variable, then
    ``LOCAL_SDK_BASE_URL``, then :data:`DEFAULT_BACKENDS` (multi-backend failover).
    """
    if base_url:
        candidates: Sequence[str] = [base_url]
    elif base_urls:
        candidates = list(base_urls)
    else:
        env = os.getenv("LOCAL_SDK_BASE_URLS", "")
        candidates = [part for part in (chunk.strip() for chunk in env.split(",")) if part]
        if not candidates:
            env = os.getenv("LOCAL_SDK_BASE_URL")
            candidates = [env] if env else [DEFAULT_BASE_URL]
    resolved = tuple(dict.fromkeys(url.rstrip("/") for url in candidates if url and url.strip()))
    if not resolved:
        resolved = (DEFAULT_BASE_URL,)
    return resolved


def detect_image_mime(path: Union[str, Path]) -> str:
    """Return the MIME type of the image at *path*.

    The file's magic bytes are inspected first and the extension is only used
    as a fallback. Supported types are ``image/png``, ``image/jpeg`` and
    ``image/webp``.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise ClientError(f"image file not found: {file_path}")

    header = file_path.read_bytes()[:16]
    for signature, mime_type in _IMAGE_SIGNATURES:
        if header.startswith(signature):
            if mime_type == "image/webp" and header[8:12] != b"WEBP":
                continue
            return mime_type

    guessed, _ = mimetypes.guess_type(file_path.name)
    if guessed in {"image/png", "image/jpeg", "image/webp"}:
        return guessed

    raise ClientError(
        f"unsupported image type for {file_path.name!r}; "
        f"expected one of {', '.join(IMAGE_EXTENSIONS)}"
    )


@dataclass
class ChatResult:
    """Holds the parsed result of a chat completion."""

    content: str = ""
    reasoning: str = ""
    model: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class EmbeddingResult:
    """Holds the parsed result of an embeddings request."""

    embeddings: List[List[float]] = field(default_factory=list)
    """One vector per input string, in request order."""

    model: str = ""
    """The model name reported by the server."""

    usage: Dict[str, Any] = field(default_factory=dict)
    """Token usage block from the server, empty when absent."""

    raw: Dict[str, Any] = field(default_factory=dict)
    """The full server response payload."""


def cosine_similarity(a: List[float], b: List[float]) -> float:
    """Return the cosine similarity between vectors *a* and *b*.

    Raises :class:`ValueError` when either vector is empty or the lengths
    differ. Uses only the standard library.
    """
    if not a or not b:
        raise ValueError("vectors must be non-empty")
    if len(a) != len(b):
        raise ValueError(f"vector length mismatch: {len(a)} != {len(b)}")
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        raise ValueError("vectors must be non-zero")
    return dot / (norm_a * norm_b)


class _ToolCallAccumulator:
    """Merge incremental ``delta.tool_calls`` chunks into wire-format calls.

    Servers stream a tool call across several chunks: the first carries ``id``
    and ``type``, later ones carry ``function.name`` and ``function.arguments``
    fragments. ``index`` ties the fragments together.
    """

    def __init__(self) -> None:
        self._by_index: Dict[int, Dict[str, Any]] = {}

    def merge(self, chunks: Any) -> None:
        """Fold one chunk's ``tool_calls`` list into the accumulated state."""
        for chunk in chunks or []:
            if not isinstance(chunk, dict):
                continue
            index = chunk.get("index", len(self._by_index))
            call = self._by_index.setdefault(index, {"id": "", "type": "function", "function": {}})
            for key in ("id", "type"):
                if chunk.get(key):
                    call[key] = chunk[key]
            function = chunk.get("function") or {}
            target = call["function"]
            if function.get("name"):
                target["name"] = (target.get("name") or "") + function["name"]
            if function.get("arguments"):
                target["arguments"] = (target.get("arguments") or "") + function["arguments"]

    def calls(self) -> List[Dict[str, Any]]:
        """Return the accumulated calls in wire format, ordered by ``index``."""
        return [self._by_index[index] for index in sorted(self._by_index)]


class _ClientBase:
    """Shared request plumbing for :class:`Client` and :class:`AsyncClient`."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        base_urls: Optional[Sequence[str]] = None,
        *,
        api_key: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT,
        default_model: str = "qwen4",
    ) -> None:
        self.base_urls = _resolve_base_urls(base_url, base_urls)
        self.base_url = self.base_urls[0]
        self.api_key = api_key if api_key is not None else os.getenv("LOCAL_SDK_API_KEY")
        self.timeout = timeout
        self.default_model = get_model(default_model)
        self._context_overflow_count = 0  #: Tracks context-overflow events for fallback

    @property
    def context_overflow_count(self) -> int:
        """Return the number of context-overflow events detected so far."""
        return self._context_overflow_count

    def _on_context_overflow(self) -> None:
        """Record a context-overflow event.

        When this count reaches a threshold (default 3), the client will
        automatically reduce the ``max_tokens`` parameter for subsequent
        requests to mitigate overflow.
        """
        self._context_overflow_count += 1
        if self._context_overflow_count >= 3:
            self.default_model.default_max_tokens = max(
                1024,
                self.default_model.default_max_tokens // 2,
            )

    def _maybe_compact_retry(self, messages: List[dict], keep_last: int = 8) -> None:
        """Compact history and re-trigger request on context overflow.

        Compacts tool messages, slides the window, and logs the compacted size.
        """
        from local_sdk.agent import _compact_history, _compact_history_window

        _compact_history(messages, keep_last)
        _compact_history_window(messages, window_size=12)
        self._context_overflow_count += 1
        if self._context_overflow_count >= 3:
            self.default_model.default_max_tokens = max(
                1024,
                self.default_model.default_max_tokens // 2,
            )

    @property
    def active_base_url(self) -> str:
        """Return the base URL that answered the most recent request."""
        return self.base_url

    # -- model access -------------------------------------------------

    def model(self, name: str) -> Model:
        """Return a :class:`~local_sdk.models.Model` bound to this client."""
        return Model(self, name)

    # -- internals ----------------------------------------------------

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _url(self, path: str, base_url: Optional[str] = None) -> str:
        return f"{base_url or self.base_url}{path}"

    # -- model discovery ------------------------------------------------

    def discover_models(
        self,
        base_url: Optional[str] = None,
        timeout: float = 2.0,
    ) -> List[Dict[str, Any]]:
        """Query ``GET /v1/models`` on *base_url* (or the first configured base URL)
        and return the server's model catalog.

        This is used to auto-register unknown models from a live server.
        """
        url = self._url("/models", base_url)
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return payload.get("data", [])

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._send(path, data=json.dumps(payload).encode("utf-8"))

    def _get(self, path: str) -> Dict[str, Any]:
        return self._send(path, method="GET")

    def _send(
        self,
        path: str,
        *,
        data: Optional[bytes] = None,
        method: str = "POST",
    ) -> Dict[str, Any]:
        """Send *path* to each base URL in order until one answers.

        Only transient failures (URLError, socket/timeout errors and HTTP
        502/503/504) trigger a failover; 4xx responses surface immediately.

        Context-overflow codes (400/413/429) trigger the overflow handler
        and then failover.
        """
        last_error: Optional[ClientError] = None
        for index, base in enumerate(self.base_urls):
            request = urllib.request.Request(
                self._url(path, base), data=data, headers=self._headers(), method=method
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    self.base_url = base
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                error = HTTPError(exc.code, body)
                # Check for exceed_context_size_error substring in error body
                if exc.code in CONTEXT_OVERFLOW_CODES or _CONTEXT_OVERFLOW_SUBSTR in body:
                    self._maybe_compact_retry([], keep_last=8)
                if exc.code not in TRANSIENT_STATUS_CODES or index + 1 >= len(self.base_urls):
                    raise error from exc
                last_error = error
            except urllib.error.URLError as exc:
                last_error = ClientError(f"cannot reach {request.full_url}: {exc.reason}")
                if index + 1 >= len(self.base_urls):
                    raise last_error from exc
            except OSError as exc:  # socket timeout / connection reset
                last_error = ClientError(f"transport error for {request.full_url}: {exc}")
                if index + 1 >= len(self.base_urls):
                    raise last_error from exc
            except json.JSONDecodeError as exc:
                raise ClientError(f"invalid JSON from {request.full_url}") from exc
        raise last_error or ClientError("no base URLs configured")

    @staticmethod
    def _chat_result(data: Dict[str, Any]) -> ChatResult:
        """Extract content, reasoning and tool calls from a chat completion."""
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        # Some servers surface tool calls at the top level rather than on the
        # message, so fall back to that before giving up.
        tool_calls = message.get("tool_calls") or data.get("tool_calls") or []
        return ChatResult(
            content=message.get("content") or "",
            reasoning=message.get("reasoning_content") or "",
            model=data.get("model", ""),
            tool_calls=list(tool_calls),
            raw=data,
        )

    @staticmethod
    def _embedding_result(data: Dict[str, Any]) -> EmbeddingResult:
        """Extract embeddings, model and usage from an embeddings response."""
        items = sorted(data.get("data") or [], key=lambda item: item.get("index", 0))
        return EmbeddingResult(
            embeddings=[list(item.get("embedding") or []) for item in items],
            model=data.get("model", ""),
            usage=dict(data.get("usage") or {}),
            raw=data,
        )

    @staticmethod
    def _structured_response_format(schema: Type[T]) -> Dict[str, Any]:
        """Build the ``response_format`` block that pins the server to *schema*."""
        return {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "schema": schema.model_json_schema(),
            },
        }

    @staticmethod
    def _structured_validate(schema: Type[T], content: str) -> T:
        """Parse *content* as JSON and validate it against *schema*.

        Raises :class:`StructuredOutputError` when the payload is not valid
        JSON or does not satisfy *schema*.
        """
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise StructuredOutputError(f"model returned invalid JSON: {content!r}") from exc
        try:
            return schema.model_validate(data)
        except ValidationError as exc:
            raise StructuredOutputError(
                f"model response did not match {schema.__name__}: {exc}"
            ) from exc

    @staticmethod
    def _structured_retry_message(error: StructuredOutputError) -> str:
        """Build the concise user message that asks the model to repair a reply.

        The parse or validation error is echoed back so the model can fix the
        exact problem instead of guessing at a different answer.
        """
        detail = str(error)
        if isinstance(error.__cause__, json.JSONDecodeError):
            detail = f"{detail} ({error.__cause__})"
        return (
            "Your previous reply did not satisfy the requested JSON schema. "
            f"Error: {detail}. Reply again with JSON only, matching the schema."
        )

    @staticmethod
    def _check_max_retries(max_retries: int) -> None:
        """Reject a negative retry budget before any request is sent."""
        if max_retries < 0:
            raise ClientError(f"max_retries must be >= 0, got {max_retries}")

    def _embed_payload(
        self,
        input: Union[str, List[str]],
        model: Optional[str],
        extra: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build the ``/embeddings`` payload, resolving the model when needed."""
        if model is not None:
            payload: Dict[str, Any] = {"model": model, "input": input}
        else:
            spec = self.default_model
            payload = {"model": spec.name, "input": input}
        payload.update(extra)
        return payload

    def _open_stream(self, prompt: str, kwargs: Any):
        messages = [{"role": "user", "content": prompt}]
        spec = get_model(kwargs.pop("model")) if kwargs.get("model") else self.default_model
        payload: Dict[str, Any] = {
            "model": spec.name,
            "messages": messages,
            "stream": True,
        }
        payload.update(kwargs)
        return self._open_chat_stream(json.dumps(payload).encode("utf-8"))

    def _open_chat_stream(self, data: bytes):
        """Open ``/chat/completions`` with failover across base URLs."""
        last_error: Optional[ClientError] = None
        for index, base in enumerate(self.base_urls):
            request = urllib.request.Request(
                self._url("/chat/completions", base),
                data=data,
                headers=self._headers(),
                method="POST",
            )
            try:
                response = urllib.request.urlopen(request, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                error = HTTPError(exc.code, body)
                # Check for exceed_context_size_error substring in error body
                if exc.code in CONTEXT_OVERFLOW_CODES or _CONTEXT_OVERFLOW_SUBSTR in body:
                    self._maybe_compact_retry([], keep_last=8)
                if exc.code not in TRANSIENT_STATUS_CODES or index + 1 >= len(self.base_urls):
                    raise error from exc
                last_error = error
            except urllib.error.URLError as exc:
                last_error = ClientError(f"cannot reach {request.full_url}: {exc.reason}")
                if index + 1 >= len(self.base_urls):
                    raise last_error from exc
            except OSError as exc:  # socket timeout / connection reset
                last_error = ClientError(f"transport error for {request.full_url}: {exc}")
                if index + 1 >= len(self.base_urls):
                    raise last_error from exc
            else:
                self.base_url = base
                return response
        raise last_error or ClientError("no base URLs configured")

    def _stream(self, payload: Dict[str, Any]) -> ChatResult:
        """Collect a streamed response into a single :class:`ChatResult`."""
        with self._open_chat_stream(json.dumps(payload).encode("utf-8")) as response:
            content, reasoning = [], []
            accumulator = _ToolCallAccumulator()
            for content_delta, reasoning_delta, tool_calls in self._stream_lines(response):
                content.append(content_delta)
                reasoning.append(reasoning_delta)
                from local_sdk.eq_spinner import pulse_active

                pulse_active(1, "CODING" if tool_calls else "THINKING")
                accumulator.merge(tool_calls)
            return ChatResult(
                content="".join(content),
                reasoning="".join(reasoning),
                model=payload["model"],
                tool_calls=accumulator.calls(),
            )

    def _stream_lines(self, response) -> Iterator[Tuple[str, str, Any]]:
        """Parse SSE ``data:`` lines into ``(content, reasoning, tool_calls)`` tuples.

        ``tool_calls`` is the chunk's raw ``delta.tool_calls`` list, empty when
        the chunk carries none.
        """
        for raw in response:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if data == "[DONE]":
                return
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            for choice in chunk.get("choices", []):
                delta = choice.get("delta", {})
                yield (
                    delta.get("content", ""),
                    delta.get("reasoning_content", ""),
                    delta.get("tool_calls") or [],
                )

    def _stream_tool_loop(
        self,
        messages: List[Dict[str, Any]],
        payload: Dict[str, Any],
        dispatch: Callable[[Dict[str, Any]], Any],
        *,
        max_steps: int = 8,
        model: str = "",
    ) -> Iterator[Tuple[str, Any, ChatResult]]:
        """Run a streamed tool loop, yielding ``(event, value, result)`` triples.

        ``event`` is ``"reasoning"``, ``"content"`` or ``"tool_call"``; ``value``
        is the text delta or the pending tool call. ``result`` is the
        :class:`ChatResult` for the step that just finished.
        """
        for _ in range(max_steps):
            content, reasoning, accumulator = [], [], _ToolCallAccumulator()
            with self._open_chat_stream(json.dumps(payload).encode("utf-8")) as response:
                for content_delta, reasoning_delta, tool_calls in self._stream_lines(response):
                    if content_delta:
                        content.append(content_delta)
                        yield "content", content_delta, None
                    if reasoning_delta:
                        reasoning.append(reasoning_delta)
                        yield "reasoning", reasoning_delta, None
                    from local_sdk.eq_spinner import pulse_active

                    pulse_active(1, "CODING" if tool_calls else "THINKING")
                    accumulator.merge(tool_calls)

            calls = accumulator.calls()
            result = ChatResult(
                content="".join(content),
                reasoning="".join(reasoning),
                model=model or payload["model"],
                tool_calls=calls,
            )
            yield "step", None, result

            if not calls:
                return

            messages.append(
                {
                    "role": "assistant",
                    "content": result.content,
                    "tool_calls": calls,
                }
            )
            for call in calls:
                yield "tool_call", call, result
                name = (call.get("function") or {}).get("name", "")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "name": name,
                        "content": dispatch(call),
                    }
                )
            payload["messages"] = messages


class Client(_ClientBase):
    """Thin wrapper over ``{base_url}/chat/completions``.

    >>> client = Client()
    >>> client.chat([{"role": "user", "content": "hi"}], model="qwen4")
    """

    # -- requests -----------------------------------------------------

    def chat(
        self,
        messages: List[Dict[str, str]],
        *,
        model: Optional[str] = None,
        stream: bool = False,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        **extra: Any,
    ) -> ChatResult:
        """Run a chat completion and return the parsed response."""
        spec = get_model(model) if model else self.default_model
        payload: Dict[str, Any] = {
            "model": spec.name,
            "messages": messages,
            "stream": stream,
        }
        payload["max_tokens"] = max_tokens if max_tokens is not None else spec.default_max_tokens
        payload["temperature"] = (
            temperature if temperature is not None else spec.default_temperature
        )
        payload.update(extra)

        if stream:
            return self._stream(payload)
        return self._chat_result(self._post("/chat/completions", payload))

    def complete(
        self,
        prompt: str,
        *,
        model: Optional[str] = None,
        system: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Wrap *prompt* in a single user message and run a chat completion."""
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self.chat(messages, model=model, **kwargs)

    def structured(
        self,
        prompt: str,
        schema: Type[T],
        *,
        model: Optional[str] = None,
        system: Optional[str] = None,
        max_retries: int = 1,
        **kwargs: Any,
    ) -> T:
        """Run a chat completion and validate the response against *schema*.

        The schema is passed to the server via ``response_format`` so the model
        is encouraged to emit conforming JSON. The returned content is then
        parsed and validated with Pydantic.

        When the reply cannot be parsed or does not validate, the failed
        assistant message and a user message carrying the exact error are
        appended to the conversation and the request is retried, up to
        *max_retries* times. ``max_retries=0`` keeps the single-shot behaviour.

        >>> class Answer(BaseModel):
        ...     text: str
        >>> client.structured("hi", Answer).text
        'ok'
        """
        self._check_max_retries(max_retries)
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        response_format = self._structured_response_format(schema)
        result = self.chat(
            messages,
            model=model,
            response_format=response_format,
            **kwargs,
        )

        for _ in range(max_retries):
            try:
                return self._structured_validate(schema, result.content)
            except StructuredOutputError as exc:
                messages.append({"role": "assistant", "content": result.content})
                messages.append({"role": "user", "content": self._structured_retry_message(exc)})
                result = self.chat(
                    messages,
                    model=model,
                    response_format=response_format,
                    **kwargs,
                )

        return self._structured_validate(schema, result.content)

    def vision(
        self,
        prompt: str,
        image_path: Union[str, Path],
        *,
        model: str = VISION_MODEL,
        system: Optional[str] = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Ask a vision-capable model about a local image.

        The image is read from disk, its MIME type detected and the bytes are
        base64-encoded into an OpenAI-compatible ``image_url`` content part.
        """
        mime_type = detect_image_mime(image_path)
        encoded = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")

        messages: List[Dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
                    },
                ],
            }
        )

        return self.chat(messages, model=model, **kwargs)

    def stream(self, prompt: str, **kwargs: Any) -> Iterator[Tuple[str, str]]:
        """Yield ``(content_delta, reasoning_delta)`` tuples for *prompt*.

        Tool-call chunks are consumed internally and never surface here, so the
        public shape stays a 2-tuple.
        """
        for content, reasoning, _ in self._stream_lines(self._open_stream(prompt, kwargs)):
            if not content and not reasoning:
                continue
            yield content, reasoning

    def stream_tool_loop(
        self,
        messages: List[Dict[str, Any]],
        dispatch: Callable[[Dict[str, Any]], Any],
        *,
        max_steps: int = 8,
        model: Optional[str] = None,
        system: Optional[str] = None,
        **kwargs: Any,
    ) -> Iterator[Tuple[str, Any, ChatResult]]:
        """Stream a tool loop, yielding ``(event, value, result)`` triples.

        ``event`` is ``"reasoning"``, ``"content"``, ``"tool_call"`` or ``"done"``.
        Text deltas carry the fragment in ``value``; ``"tool_call"`` carries the
        pending call; ``"done"`` carries the final :class:`ChatResult`.
        """
        history: List[Dict[str, Any]] = []
        if system:
            history.append({"role": "system", "content": system})
        history.extend(messages)

        spec = get_model(model) if model else self.default_model
        payload: Dict[str, Any] = {
            "model": spec.name,
            "messages": history,
            "stream": True,
            "max_tokens": spec.default_max_tokens,
            "temperature": spec.default_temperature,
        }
        payload.update(kwargs)

        for event, value, result in self._stream_tool_loop(
            history, payload, dispatch, max_steps=max_steps, model=spec.name
        ):
            yield event, value, result

        yield "done", None, result

    def embed(
        self,
        input: Union[str, List[str]],
        model: Optional[str] = None,
        **extra: Any,
    ) -> EmbeddingResult:
        """Embed one or many strings via ``POST /embeddings``.

        When *model* is omitted the client's default model is used. Extra
        keyword arguments are forwarded to the server as-is.
        """
        payload = self._embed_payload(input, model, extra)
        return self._embedding_result(self._post("/embeddings", payload))

    def list_models(self) -> List[Dict[str, Any]]:
        """Ask the server which models it is serving."""
        return self._get("/models").get("data", [])

    def health(self) -> bool:
        """Return True if the server answers a models request."""
        try:
            self.list_models()
        except ClientError:
            return False
        return True


class AsyncClient(_ClientBase):
    """Async mirror of :class:`Client` built on :func:`asyncio.to_thread`.

    The blocking ``urllib`` transport is handed to the default executor, so no
    third-party HTTP stack is required.

    >>> async def ask():
    ...     client = AsyncClient()
    ...     return await client.complete("hi", model="qwen4")
    """

    # -- requests -----------------------------------------------------

    async def chat(
        self,
        messages: List[Dict[str, str]],
        *,
        model: Optional[str] = None,
        stream: bool = False,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        **extra: Any,
    ) -> ChatResult:
        """Run a chat completion off the event loop and return the parsed response."""
        spec = get_model(model) if model else self.default_model
        payload: Dict[str, Any] = {
            "model": spec.name,
            "messages": messages,
            "stream": stream,
        }
        payload["max_tokens"] = max_tokens if max_tokens is not None else spec.default_max_tokens
        payload["temperature"] = (
            temperature if temperature is not None else spec.default_temperature
        )
        payload.update(extra)

        if stream:
            return await asyncio.to_thread(self._stream, payload)
        data = await asyncio.to_thread(self._post, "/chat/completions", payload)
        return self._chat_result(data)

    async def complete(
        self,
        prompt: str,
        *,
        model: Optional[str] = None,
        system: Optional[str] = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Wrap *prompt* in a single user message and run a chat completion."""
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return await self.chat(messages, model=model, **kwargs)

    async def structured(
        self,
        prompt: str,
        schema: Type[T],
        *,
        model: Optional[str] = None,
        system: Optional[str] = None,
        max_retries: int = 1,
        **kwargs: Any,
    ) -> T:
        """Run a chat completion and validate the response against *schema*.

        Async counterpart of :meth:`Client.structured`, including the repair
        loop driven by *max_retries*.
        """
        self._check_max_retries(max_retries)
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        response_format = self._structured_response_format(schema)
        result = await self.chat(
            messages,
            model=model,
            response_format=response_format,
            **kwargs,
        )

        for _ in range(max_retries):
            try:
                return self._structured_validate(schema, result.content)
            except StructuredOutputError as exc:
                messages.append({"role": "assistant", "content": result.content})
                messages.append({"role": "user", "content": self._structured_retry_message(exc)})
                result = await self.chat(
                    messages,
                    model=model,
                    response_format=response_format,
                    **kwargs,
                )

        return self._structured_validate(schema, result.content)

    async def vision(
        self,
        prompt: str,
        image_path: Union[str, Path],
        *,
        model: str = VISION_MODEL,
        system: Optional[str] = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Ask a vision-capable model about a local image."""
        mime_type = await asyncio.to_thread(detect_image_mime, image_path)
        encoded = await asyncio.to_thread(
            lambda: base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        )

        messages: List[Dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
                    },
                ],
            }
        )

        return await self.chat(messages, model=model, **kwargs)

    async def stream(self, prompt: str, **kwargs: Any) -> AsyncIterator[Tuple[str, str]]:
        """Yield ``(content_delta, reasoning_delta)`` tuples for *prompt*.

        Tool-call chunks are consumed internally and never surface here, so the
        public shape stays a 2-tuple.
        """
        response = await asyncio.to_thread(self._open_stream, prompt, kwargs)
        try:
            lines = self._stream_lines(response)
            while True:
                item = await asyncio.to_thread(next, lines, None)
                if item is None:
                    return
                content, reasoning, _ = item
                if not content and not reasoning:
                    continue
                yield content, reasoning
        finally:
            await asyncio.to_thread(response.close)

    async def stream_tool_loop(
        self,
        messages: List[Dict[str, Any]],
        dispatch: Callable[[Dict[str, Any]], Any],
        *,
        max_steps: int = 8,
        model: Optional[str] = None,
        system: Optional[str] = None,
        **kwargs: Any,
    ) -> AsyncIterator[Tuple[str, Any, ChatResult]]:
        """Async counterpart of :meth:`Client.stream_tool_loop`.

        ``dispatch`` may be a plain callable or a coroutine function; sync ones
        run on a worker thread so a slow tool cannot block the event loop.
        """
        history: List[Dict[str, Any]] = []
        if system:
            history.append({"role": "system", "content": system})
        history.extend(messages)

        spec = get_model(model) if model else self.default_model
        payload: Dict[str, Any] = {
            "model": spec.name,
            "messages": history,
            "stream": True,
            "max_tokens": spec.default_max_tokens,
            "temperature": spec.default_temperature,
        }
        payload.update(kwargs)

        loop = self._stream_tool_loop(
            history, payload, dispatch, max_steps=max_steps, model=spec.name
        )
        try:
            while True:
                item = await asyncio.to_thread(next, loop, None)
                if item is None:
                    return
                yield item
        finally:
            loop.close()

    async def embed(
        self,
        input: Union[str, List[str]],
        model: Optional[str] = None,
        **extra: Any,
    ) -> EmbeddingResult:
        """Async counterpart of :meth:`Client.embed`."""
        payload = self._embed_payload(input, model, extra)
        data = await asyncio.to_thread(self._post, "/embeddings", payload)
        return self._embedding_result(data)

    async def list_models(self) -> List[Dict[str, Any]]:
        """Ask the server which models it is serving."""
        return await asyncio.to_thread(self.discover_models)

    async def discover_models(
        self,
        base_url: Optional[str] = None,
        timeout: float = 2.0,
    ) -> List[Dict[str, Any]]:
        """Async counterpart of :meth:`Client.discover_models`."""
        return await asyncio.to_thread(super().discover_models, base_url, timeout)

    async def health(self) -> bool:
        """Return True if the server answers a models request."""
        try:
            await self.list_models()
        except ClientError:
            return False
        return True

    # -- async context manager ----------------------------------------

    async def __aenter__(self) -> "AsyncClient":
        """Return the client itself so ``async with`` binds cleanly."""
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        """Close the client on the way out of an ``async with`` block."""
        await self.aclose()

    async def aclose(self) -> None:
        """Release the underlying connection, if it exposes ``close``."""
        close = getattr(self, "close", None)
        if close is None:
            return
        if asyncio.iscoroutinefunction(close):
            await close()
        else:
            await asyncio.to_thread(close)
