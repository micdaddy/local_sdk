"""Typed tool-calling helpers built on top of :class:`~local_sdk.client.Client`.

The module converts plain Python callables into OpenAI-compatible JSON tool
schemas and runs a deterministic tool-calling loop: the model is asked to
answer, any ``tool_calls`` it returns are executed locally, the results are fed
back as ``role: "tool"`` messages, and the cycle repeats until the model
produces a final answer or ``max_steps`` is exhausted.
"""

import asyncio
import inspect
import json
import types
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel

from local_sdk.client import ChatResult, Client, ClientError

#: JSON Schema types that OpenAI tool parameters may use.
_JSON_TYPES = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}

#: Sentinel returned by a tool that declares no return annotation.
_UNSET = object()


class ToolError(ClientError):
    """Base class for errors raised while building or running tools."""


class ToolLimitExceeded(ToolError):
    """The tool-calling loop did not converge within ``max_steps``."""


def _resolve(annotation: Any) -> Any:
    """Best-effort unwrap of ``Optional[X]`` / ``Union[X, None]`` annotations.

    Handles ``typing.Optional``/``typing.Union``, PEP 604 ``X | None``
    (``types.UnionType``), and string forward references such as ``"int | None"``.
    """
    origin = getattr(annotation, "__origin__", None)
    if origin is None:
        # PEP 604 unions (``int | None``) have no ``__origin__``.
        if isinstance(annotation, types.UnionType):
            args = [a for a in annotation.__args__ if a is not type(None)]
            return args[0] if len(args) == 1 else annotation
        # A string annotation is a forward reference; evaluate it so that
        # spellings like ``"int | None"`` become real union objects.
        if isinstance(annotation, str):
            try:
                return _resolve(_eval_forward_ref(annotation))
            except Exception:
                return annotation
        return annotation
    args = [a for a in getattr(annotation, "__args__", ()) if a is not type(None)]
    if len(args) == 1:
        return args[0]
    return annotation


def _eval_forward_ref(annotation: str) -> Any:
    """Evaluate a string annotation into a real type object."""
    return eval(annotation, {"None": type(None)}, {})  # noqa: S307


def _json_type(annotation: Any) -> str:
    """Map a Python annotation onto a JSON Schema type name."""
    annotation = _resolve(annotation)
    if annotation is inspect.Parameter.empty or annotation is Any:
        return "string"
    if isinstance(annotation, type):
        if issubclass(annotation, bool):
            return "boolean"
        if issubclass(annotation, int):
            return "integer"
        if issubclass(annotation, float):
            return "number"
        if issubclass(annotation, str):
            return "string"
        if issubclass(annotation, (list, tuple, set)):
            return "array"
        if issubclass(annotation, dict):
            return "object"
        if issubclass(annotation, BaseModel):
            return "object"
    return "string"


def _parse_docstring(doc: Optional[str]) -> Tuple[str, Dict[str, str]]:
    """Split a docstring into a summary and per-parameter descriptions.

    Supports both ``:param name: text`` / ``:returns: text`` reST fields and a
    simple ``name: text`` listing under an ``Args:`` heading.
    """
    if not doc:
        return "", {}

    summary_lines: List[str] = []
    params: Dict[str, str] = {}
    returns = ""
    current: Optional[str] = None
    buffer: List[str] = []

    def flush() -> None:
        nonlocal current, buffer
        if current is not None:
            text = " ".join(part.strip() for part in buffer if part.strip())
            if current == "returns":
                nonlocal returns
                returns = text
            else:
                params[current] = text
        current, buffer = None, []

    for raw_line in doc.splitlines():
        line = raw_line.strip()
        lowered = line.lower()
        if lowered.startswith(":param "):
            flush()
            rest = line[len(":param ") :].strip()
            name, _, description = rest.partition(":")
            current, buffer = name.strip(), [description]
        elif lowered.startswith(":return"):
            flush()
            current = "returns"
            buffer = [line.split(":", 1)[1] if ":" in line else ""]
        elif lowered.startswith(("args:", "arguments:", "parameters:")):
            flush()
        elif line and line[0].isalpha() and ":" in line and current is None:
            name, _, description = line.partition(":")
            if name.strip().replace("_", "").isalnum() and not line.startswith(" "):
                current, buffer = name.strip(), [description]
                continue
            summary_lines.append(line)
        elif current is None:
            summary_lines.append(line)
        else:
            buffer.append(line)

    flush()
    return " ".join(part.strip() for part in summary_lines if part.strip()).strip(), params


def tool_schema(fn: Callable[..., Any], *, name: Optional[str] = None) -> Dict[str, Any]:
    """Build an OpenAI function-calling schema for *fn*.

    >>> def add(a: int, b: int) -> int:
    ...     '''Add two numbers.'''
    ...     return a + b
    >>> tool_schema(add)["function"]["name"]
    'add'
    """
    if not callable(fn):
        raise ToolError(f"{fn!r} is not callable")

    signature = inspect.signature(fn)
    summary, doc_params = _parse_docstring(inspect.getdoc(fn))

    properties: Dict[str, Any] = {}
    required: List[str] = []
    for param in signature.parameters.values():
        if param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        prop: Dict[str, Any] = {"type": _json_type(param.annotation)}
        description = doc_params.get(param.name)
        if description:
            prop["description"] = description
        if param.default is not inspect.Parameter.empty:
            prop["default"] = param.default
        else:
            required.append(param.name)
        properties[param.name] = prop

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": required,
    }
    if _json_type(signature.return_annotation) != "string":
        parameters["returns"] = _json_type(signature.return_annotation)

    function: Dict[str, Any] = {
        "name": name or getattr(fn, "__name__", None) or "tool",
        "parameters": parameters,
    }
    if summary:
        function["description"] = summary
    return {"type": "function", "function": function}


@dataclass
class ToolCall:
    """A single tool invocation requested by the model."""

    name: str
    arguments: Dict[str, Any]
    result: Any = None
    error: Optional[str] = None


@dataclass
class ToolRunResult:
    """Outcome of :func:`run_tool_loop`."""

    content: str = ""
    reasoning: str = ""
    model: str = ""
    steps: int = 0
    calls: List[ToolCall] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)


class ToolRegistry:
    """An ordered collection of callables exposed to the model as tools."""

    def __init__(self, tools: Sequence[Callable[..., Any]] = ()) -> None:
        self._functions: Dict[str, Callable[..., Any]] = {}
        for tool in tools:
            self.register(tool)

    def register(self, fn: Callable[..., Any], *, name: Optional[str] = None) -> str:
        """Add *fn* to the registry and return its tool name."""
        tool_name = name or getattr(fn, "__name__", None)
        if not tool_name:
            raise ToolError(f"cannot infer a tool name for {fn!r}")
        if tool_name in self._functions:
            raise ToolError(f"duplicate tool name: {tool_name!r}")
        self._functions[tool_name] = fn
        return tool_name

    def __contains__(self, name: object) -> bool:
        return name in self._functions

    def __len__(self) -> int:
        return len(self._functions)

    def names(self) -> List[str]:
        return list(self._functions)

    def schemas(self) -> List[Dict[str, Any]]:
        """Return the OpenAI tool schemas for every registered callable."""
        return [tool_schema(fn, name=name) for name, fn in self._functions.items()]

    def dispatch(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """Call the registered tool *name* with *arguments*."""
        fn = self._functions.get(name)
        if fn is None:
            raise ToolError(f"unknown tool: {name!r}")
        try:
            return fn(**(arguments or {}))
        except ToolError:
            raise
        except Exception as exc:  # surfaced back to the model as a tool error
            raise ToolError(f"tool {name!r} failed: {exc}") from exc


def _coerce_arguments(raw: Any) -> Dict[str, Any]:
    """Normalise a model-supplied argument blob into a dict."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (bytes, str)):
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        if not text.strip():
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ToolError(f"tool arguments are not valid JSON: {raw!r}") from exc
        # Some models double-encode the payload, so a JSON string may itself
        # hold the JSON object. Unwrap one extra level in that case.
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except json.JSONDecodeError:
                parsed = None
        if not isinstance(parsed, dict):
            raise ToolError(f"tool arguments must be a JSON object: {raw!r}")
        return parsed
    raise ToolError(f"unsupported tool arguments: {raw!r}")


def _as_dict(response: Any) -> Dict[str, Any]:
    """Normalise a client response into a plain dict.

    :class:`~local_sdk.client.Client.chat` returns a :class:`ChatResult`
    dataclass, while test doubles and raw HTTP payloads return dicts.
    """
    if isinstance(response, dict):
        return response
    if response is None:
        return {}
    # ChatResult is matched before the generic model_dump branches so its
    # tool_calls are rebuilt into the wire shape run_tool_loop expects.
    if isinstance(response, ChatResult):
        return {
            "model": response.model,
            "choices": [
                {
                    "message": {
                        "content": response.content,
                        "reasoning_content": response.reasoning,
                        "tool_calls": list(response.tool_calls or []),
                    }
                }
            ],
        }
    if isinstance(response, BaseModel):
        return response.model_dump()
    if hasattr(response, "model_dump"):
        return response.model_dump()
    if hasattr(response, "__dict__"):
        return {k: v for k, v in vars(response).items() if not k.startswith("_")}
    raise ToolError(f"unsupported chat response: {response!r}")


def _tool_message(value: Any) -> str:
    """Serialise a tool return value for a ``role: tool`` message."""
    if isinstance(value, str):
        return value
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    try:
        return json.dumps(value, default=str)
    except (TypeError, ValueError):
        return str(value)


def run_tool_loop(
    client: Client,
    prompt: str,
    registry: ToolRegistry,
    *,
    max_steps: int = 8,
    model: Optional[str] = None,
    system: Optional[str] = None,
    **kwargs: Any,
) -> ToolRunResult:
    """Run *prompt* against *client*, executing tools until a final answer.

    The loop is deterministic: each iteration sends the full message history
    with ``tools`` attached, executes every ``tool_calls`` entry the model
    returned, and appends the results. It stops as soon as the model replies
    without tool calls, or raises :class:`ToolLimitExceeded` after *max_steps*
    iterations.
    """
    if max_steps < 1:
        raise ToolError("max_steps must be >= 1")

    messages: List[Dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    tools = registry.schemas()
    result = ToolRunResult()

    for step in range(1, max_steps + 1):
        response = client.chat(
            messages,
            model=model,
            tools=tools,
            **kwargs,
        )
        data = _as_dict(response)
        message = (data.get("choices") or [{}])[0].get("message", {})
        result.model = data.get("model", "") or result.model
        result.reasoning = message.get("reasoning_content", "") or result.reasoning
        result.raw = data

        tool_calls = message.get("tool_calls") or getattr(response, "tool_calls", None) or []
        if not tool_calls:
            result.content = message.get("content", "") or ""
            result.steps = step
            return result

        messages.append(
            {
                "role": "assistant",
                "content": message.get("content") or "",
                "tool_calls": tool_calls,
            }
        )

        for call in tool_calls:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            name = function.get("name", "")
            try:
                arguments = _coerce_arguments(function.get("arguments"))
                value = registry.dispatch(name, arguments)
            except ToolError as exc:
                result.calls.append(
                    ToolCall(name=name, arguments={}, error=str(exc))
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "name": name,
                        "content": f"error: {exc}",
                    }
                )
                continue

            result.calls.append(ToolCall(name=name, arguments=arguments, result=value))
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "name": name,
                    "content": _tool_message(value),
                }
            )

    raise ToolLimitExceeded(
        f"tool loop did not finish within {max_steps} steps "
        f"({len(result.calls)} tool calls made)"
    )


async def _maybe_await(value: Any) -> Any:
    """Await *value* when it is awaitable, otherwise return it unchanged."""
    if inspect.isawaitable(value):
        return await value
    return value


async def async_run_tool_loop(
    client: Client,
    prompt: str,
    registry: ToolRegistry,
    *,
    max_steps: int = 8,
    model: Optional[str] = None,
    system: Optional[str] = None,
    **kwargs: Any,
) -> ToolRunResult:
    """Run *prompt* against *client*, executing tools until a final answer.

    Async counterpart of :func:`run_tool_loop`. Registered callables may be
    plain functions or coroutine functions: sync ones are dispatched on a
    worker thread so a slow tool cannot block the event loop.
    """
    if max_steps < 1:
        raise ToolError("max_steps must be >= 1")

    messages: List[Dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    tools = registry.schemas()
    result = ToolRunResult()

    for step in range(1, max_steps + 1):
        response = await _maybe_await(
            client.chat(messages, model=model, tools=tools, **kwargs)
        )
        data = _as_dict(response)
        message = (data.get("choices") or [{}])[0].get("message", {})
        result.model = data.get("model", "") or result.model
        result.reasoning = message.get("reasoning_content", "") or result.reasoning
        result.raw = data

        tool_calls = message.get("tool_calls") or getattr(response, "tool_calls", None) or []
        if not tool_calls:
            result.content = message.get("content", "") or ""
            result.steps = step
            return result

        messages.append(
            {
                "role": "assistant",
                "content": message.get("content") or "",
                "tool_calls": tool_calls,
            }
        )

        for call in tool_calls:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            name = function.get("name", "")
            try:
                arguments = _coerce_arguments(function.get("arguments"))
                value = await _dispatch_async(registry, name, arguments)
            except ToolError as exc:
                result.calls.append(
                    ToolCall(name=name, arguments={}, error=str(exc))
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "name": name,
                        "content": f"error: {exc}",
                    }
                )
                continue

            result.calls.append(ToolCall(name=name, arguments=arguments, result=value))
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "name": name,
                    "content": _tool_message(value),
                }
            )

    raise ToolLimitExceeded(
        f"tool loop did not finish within {max_steps} steps "
        f"({len(result.calls)} tool calls made)"
    )


async def _dispatch_async(
    registry: ToolRegistry, name: str, arguments: Dict[str, Any]
) -> Any:
    """Invoke a registered tool, offloading sync callables to a worker thread."""
    fn = registry._functions.get(name)
    if fn is None:
        raise ToolError(f"unknown tool: {name!r}")
    try:
        if inspect.iscoroutinefunction(fn):
            return await fn(**arguments)
        return await asyncio.to_thread(lambda: fn(**arguments))
    except ToolError:
        raise
    except Exception as exc:  # surfaced back to the model as a tool error
        raise ToolError(f"tool {name!r} failed: {exc}") from exc


__all__ = [
    "ToolCall",
    "ToolError",
    "ToolLimitExceeded",
    "ToolRegistry",
    "ToolRunResult",
    "async_run_tool_loop",
    "run_tool_loop",
    "tool_schema",
]
