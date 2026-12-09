"""HTTP client for a local OpenAI-compatible server."""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple, Type, TypeVar

from pydantic import BaseModel, ValidationError

from local_sdk.models import Model, ModelSpec, get_model

DEFAULT_BASE_URL = "http://localhost:8080/v1"
DEFAULT_TIMEOUT = 120.0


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


@dataclass
class ChatResult:
    """Holds the parsed result of a chat completion."""

    content: str = ""
    reasoning: str = ""
    model: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)


class Client:
    """Thin wrapper over ``{base_url}/chat/completions``.

    >>> client = Client()
    >>> client.chat([{"role": "user", "content": "hi"}], model="qwen4")
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        api_key: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT,
        default_model: str = "qwen4",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.default_model = get_model(default_model)

    # -- model access -------------------------------------------------

    def model(self, name: str) -> Model:
        """Return a :class:`~local_sdk.models.Model` bound to this client."""
        return Model(self, name)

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
    ) -> Dict[str, Any]:
        """Run a chat completion and return the parsed response."""
        spec = get_model(model) if model else self.default_model
        payload: Dict[str, Any] = {
            "model": spec.name,
            "messages": messages,
            "stream": stream,
        }
        payload["max_tokens"] = (
            max_tokens if max_tokens is not None else spec.default_max_tokens
        )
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
        **kwargs: Any,
    ) -> T:
        """Run a chat completion and validate the response against *schema*.

        The schema is passed to the server via ``response_format`` so the model
        is encouraged to emit conforming JSON. The returned content is then
        parsed and validated with Pydantic.

        >>> class Answer(BaseModel):
        ...     text: str
        >>> client.structured("hi", Answer).text
        'ok'
        """
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": schema.__name__,
                "schema": schema.model_json_schema(),
            },
        }

        result = self.chat(
            messages,
            model=model,
            response_format=response_format,
            **kwargs,
        )

        try:
            data = json.loads(result.content)
        except json.JSONDecodeError as exc:
            raise StructuredOutputError(
                f"model returned invalid JSON: {result.content!r}"
            ) from exc

        try:
            return schema.model_validate(data)
        except ValidationError as exc:
            raise StructuredOutputError(
                f"model response did not match {schema.__name__}: {exc}"
            ) from exc

    def stream(self, prompt: str, **kwargs: Any) -> Iterator[Tuple[str, str]]:
        """Yield ``(content_delta, reasoning_delta)`` tuples for *prompt*."""
        return self._stream_lines(self._open_stream(prompt, kwargs))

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

    # -- internals ----------------------------------------------------

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        request = urllib.request.Request(
            self._url(path),
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        return self._send(request)

    def _get(self, path: str) -> Dict[str, Any]:
        request = urllib.request.Request(
            self._url(path), headers=self._headers(), method="GET"
        )
        return self._send(request)

    def _send(self, request: urllib.request.Request) -> Dict[str, Any]:
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise HTTPError(exc.code, exc.read().decode("utf-8", "replace")) from exc
        except urllib.error.URLError as exc:
            raise ClientError(f"cannot reach {request.full_url}: {exc.reason}") from exc
        except TimeoutError as exc:  # noqa: UP041 - stdlib socket timeout
            raise ClientError(f"request to {request.full_url} timed out") from exc
        except json.JSONDecodeError as exc:
            raise ClientError(f"invalid JSON from {request.full_url}") from exc

    @staticmethod
    def _chat_result(data: Dict[str, Any]) -> ChatResult:
        """Extract content and reasoning_content from a chat completion response."""
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message", {})
        return ChatResult(
            content=message.get("content", ""),
            reasoning=message.get("reasoning_content", ""),
            model=data.get("model", ""),
            raw=data,
        )

    def _open_stream(self, prompt: str, kwargs: Any):
        messages = [{"role": "user", "content": prompt}]
        spec = get_model(kwargs.pop("model")) if kwargs.get("model") else self.default_model
        payload: Dict[str, Any] = {
            "model": spec.name,
            "messages": messages,
            "stream": True,
        }
        payload.update(kwargs)
        request = urllib.request.Request(
            self._url("/chat/completions"),
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            return urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            raise HTTPError(exc.code, exc.read().decode("utf-8", "replace")) from exc
        except urllib.error.URLError as exc:
            raise ClientError(f"cannot reach {request.full_url}: {exc.reason}") from exc

    def _stream(self, payload: Dict[str, Any]) -> ChatResult:
        """Collect a streamed response into a single :class:`ChatResult`."""
        request = urllib.request.Request(
            self._url("/chat/completions"),
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        with self._open_raw(request) as response:
            content, reasoning = [], []
            for content_delta, reasoning_delta in self._stream_lines(response):
                content.append(content_delta)
                reasoning.append(reasoning_delta)
            return ChatResult(
                content="".join(content),
                reasoning="".join(reasoning),
                model=payload["model"],
            )

    def _open_raw(self, request: urllib.request.Request):
        try:
            return urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            raise HTTPError(exc.code, exc.read().decode("utf-8", "replace")) from exc
        except urllib.error.URLError as exc:
            raise ClientError(f"cannot reach {request.full_url}: {exc.reason}") from exc

    def _stream_lines(self, response) -> Iterator[Tuple[str, str]]:
        """Parse SSE ``data:`` lines into ``(content_delta, reasoning_delta)`` tuples."""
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
                )
