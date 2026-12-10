"""Internal runtime helpers for worker blackboard state, schema checks, and retries."""

import json
import threading
from typing import Any, Dict, Optional

from local_sdk.client import Client, ClientError
from local_sdk.models import get_model
from local_sdk.tools import ToolRegistry, ToolRunResult, async_run_tool_loop, run_tool_loop

_JSON_TYPES: Dict[str, Any] = {
    "object": dict,
    "array": list,
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "null": type(None),
}


def validate_json_schema(value: Any, schema: Dict[str, Any]) -> Optional[str]:
    """Validate *value* against a subset of JSON Schema (type, required, properties)."""
    et = schema.get("type")
    if isinstance(et, str) and et in _JSON_TYPES:
        if (et in ("integer", "number") and isinstance(value, bool)) or not isinstance(
            value, _JSON_TYPES[et]
        ):
            return f"expected {et}, got {type(value).__name__}"
    if isinstance(value, dict):
        for req in schema.get("required") or ():
            if req not in value:
                return f"missing required property {req!r}"
        for key, sub in (schema.get("properties") or {}).items():
            if key in value and isinstance(sub, dict):
                err = validate_json_schema(value[key], sub)
                if err is not None:
                    return f"property {key!r}: {err}"
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for idx, item in enumerate(value):
            err = validate_json_schema(item, schema["items"])
            if err is not None:
                return f"item {idx}: {err}"
    return None


def build_runtime_registry(
    base: ToolRegistry,
    board: Optional[Dict[str, Any]],
    board_lock: Optional[threading.Lock],
    *,
    can_read: bool,
    can_write: bool,
) -> ToolRegistry:
    """Return *base* augmented with thread-safe blackboard tools when requested."""
    if board is None or (not can_read and not can_write):
        return base
    lock = board_lock or threading.Lock()
    reg = ToolRegistry()
    for name in base.names():
        reg.register(base.dispatch, name=name)

    if can_read:

        def state_keys() -> str:
            """List all keys currently stored in the shared workflow state."""
            with lock:
                return json.dumps(sorted(board.keys()))

        def state_read(key: str) -> str:
            """Read a value from the shared workflow state by *key*."""
            with lock:
                if key not in board:
                    return json.dumps({"error": f"unknown key: {key}"})
                return json.dumps(board[key], default=str)

        reg.register(state_keys)
        reg.register(state_read)

    if can_write:

        def state_write(key: str, value: Any) -> str:
            """Store *value* under *key* in the shared workflow state."""
            with lock:
                board[key] = value
            return f"saved {key}"

        reg.register(state_write)

    return reg


def run_with_fallback(
    client: Client,
    prompt: str,
    reg: ToolRegistry,
    *,
    primary_model: str,
    max_retries: int,
    fallback_model: Optional[str],
    max_steps: int,
    system: Optional[str],
    on_retry: Any,
) -> ToolRunResult:
    """Execute ``run_tool_loop`` with retries and optional fallback model escalation."""
    models = [primary_model] * (max_retries + 1)
    if fallback_model:
        models.append(get_model(fallback_model).name)
    last_exc: Optional[ClientError] = None
    for idx, model_name in enumerate(models):
        if idx > 0:
            on_retry(idx, model_name, str(last_exc or ""))
        try:
            return run_tool_loop(
                client,
                prompt,
                reg,
                max_steps=max_steps,
                model=model_name,
                system=system,
            )
        except ClientError as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise ClientError("no model attempts configured")


async def async_run_with_fallback(
    client: Client,
    prompt: str,
    reg: ToolRegistry,
    *,
    primary_model: str,
    max_retries: int,
    fallback_model: Optional[str],
    max_steps: int,
    system: Optional[str],
    on_retry: Any,
) -> ToolRunResult:
    """Async counterpart to :func:`run_with_fallback`."""
    models = [primary_model] * (max_retries + 1)
    if fallback_model:
        models.append(get_model(fallback_model).name)
    last_exc: Optional[ClientError] = None
    for idx, model_name in enumerate(models):
        if idx > 0:
            on_retry(idx, model_name, str(last_exc or ""))
        try:
            return await async_run_tool_loop(
                client,
                prompt,
                reg,
                max_steps=max_steps,
                model=model_name,
                system=system,
            )
        except ClientError as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise ClientError("no model attempts configured")
