"""Smoke test for the local SDK against a running OpenAI-compatible server.

Exercises four features in sequence and prints a status line for each:

1. ``Client.chat`` with the ``qwen4`` model.
2. ``Client.structured`` with a Pydantic response model.
3. ``run_tool_loop`` with a sample tool.
4. ``qwen4-think`` reasoning output.

Usage::

    python examples/smoke_test.py [--base-url URL] [--timeout SECONDS]
"""

import argparse
import asyncio
import sys
from typing import Any, Optional

from pydantic import BaseModel

from local_sdk.client import AsyncClient, Client, ClientError, DEFAULT_BASE_URL
from local_sdk.tools import (
    ToolRegistry,
    async_run_tool_loop,
    run_tool_loop,
    stream_tool_loop,
)

#: Number of steps the smoke test runs, used by :func:`_step` for progress output.
TOTAL_STEPS = 6


# -- sample tool ------------------------------------------------------


def add(a: int, b: int) -> int:
    """Add two integers.

    :param a: the first addend
    :param b: the second addend
    :returns: the sum
    """
    return a + b


# -- structured output schema -----------------------------------------


class Answer(BaseModel):
    """A structured answer returned by the model."""

    text: str
    confidence: float


# -- helpers ----------------------------------------------------------


def _preview(value: Optional[str], limit: int = 120) -> str:
    """Collapse *value* onto a single line and truncate it."""
    if not value:
        return "(empty)"
    flat = " ".join(value.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _step(client: Any, index: int, title: str) -> None:
    print(f"\n[{index}/{TOTAL_STEPS}] {title}")


def _ok(detail: str) -> None:
    print(f"      OK   {detail}")


def _fail(title: str, exc: BaseException) -> None:
    print(f"      FAIL {title}: {type(exc).__name__}: {exc}")


# -- steps ------------------------------------------------------------


def step_chat(client: Client) -> None:
    """Send a plain chat completion to qwen4."""
    _step(client, 1, "Client.chat (qwen4)")
    result = client.chat(
        [{"role": "user", "content": "Reply with exactly: pong"}],
        model="qwen4",
    )
    _ok(f"model={result.model or 'qwen4'} content={_preview(result.content)!r}")


def step_structured(client: Client) -> None:
    """Ask for a JSON response validated against :class:`Answer`."""
    _step(client, 2, "Client.structured (Answer schema)")
    answer = client.structured(
        "Give a one-sentence answer to: what is 2 + 2? "
        "Also rate your confidence from 0 to 1.",
        Answer,
        model="qwen4",
    )
    _ok(f"text={_preview(answer.text)!r} confidence={answer.confidence}")


def step_tool_loop(client: Client) -> None:
    """Run the tool-calling loop with the :func:`add` sample tool."""
    _step(client, 3, "run_tool_loop (add tool)")
    run = run_tool_loop(
        client,
        "What is 20 + 22? Use the add tool.",
        ToolRegistry([add]),
        model="qwen4",
    )
    calls = ", ".join(
        f"{c.name}({c.arguments}) -> {c.result}" if c.error is None
        else f"{c.name} -> error: {c.error}"
        for c in run.calls
    )
    if not run.calls:
        print("      WARN the model answered without calling the add tool")
    elif run.calls[0].error is not None:
        print("      WARN the add tool call reported an error")
    _ok(
        f"steps={run.steps} tool_calls={len(run.calls)} "
        f"calls=[{calls}] content={_preview(run.content)!r}"
    )


def step_reasoning(client: Client) -> None:
    """Check that qwen4-think returns reasoning_content."""
    _step(client, 4, "qwen4-think reasoning")
    result = client.chat(
        [{"role": "user", "content": "What is 17 * 23? Think it through."}],
        model="qwen4-think",
    )
    if not result.reasoning:
        print("      WARN the server returned no reasoning_content")
    _ok(
        f"model={result.model or 'qwen4-think'} "
        f"reasoning={_preview(result.reasoning, 80)!r} "
        f"content={_preview(result.content, 80)!r}"
    )


# -- async step -------------------------------------------------------


async def multiply(a: int, b: int) -> int:
    """Multiply two integers.

    :param a: the first factor
    :param b: the second factor
    :returns: the product
    """
    return a * b


async def _run_async_step(
    base_url: str, timeout: float, model: str
) -> Any:
    async with AsyncClient(base_url, timeout=timeout) as client:
        return await async_run_tool_loop(
            client,
            "What is 6 * 7? Use the multiply tool.",
            ToolRegistry([multiply]),
            model=model,
        )


def step_async_tool_loop(base_url: str, timeout: float) -> None:
    """Run the async tool loop against AsyncClient with a coroutine tool."""
    _step(None, 5, "async_run_tool_loop (multiply tool)")
    run = asyncio.run(_run_async_step(base_url, timeout, "qwen4"))
    calls = ", ".join(
        f"{c.name}({c.arguments}) -> {c.result}" if c.error is None
        else f"{c.name} -> error: {c.error}"
        for c in run.calls
    )
    if not run.calls:
        print("      WARN the model answered without calling the multiply tool")
    elif run.calls[0].error is not None:
        print("      WARN the multiply tool call reported an error")
    _ok(
        f"steps={run.steps} tool_calls={len(run.calls)} "
        f"calls=[{calls}] content={_preview(run.content)!r}"
    )


def step_stream_tool_loop(client: Client) -> None:
    """Stream the tool loop and report the events the server produced."""
    _step(client, 6, "stream_tool_loop (add tool)")
    events = list(
        stream_tool_loop(
            client,
            "What is 20 + 22? Use the add tool.",
            ToolRegistry([add]),
            model="qwen4",
        )
    )
    counts: dict = {}
    for event in events:
        counts[event.type] = counts.get(event.type, 0) + 1
    result = events[-1].result if events else None
    if result is None or not result.calls:
        print("      WARN the model answered without calling the add tool")
    _ok(
        f"steps={result.steps if result else 0} "
        f"events={counts} content={_preview(result.content if result else '')!r}"
    )


# -- entry point ------------------------------------------------------


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"server base URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="per-request timeout in seconds (default: 120)",
    )
    args = parser.parse_args(argv)

    client = Client(args.base_url, timeout=args.timeout)

    print(f"smoke test against {client.base_url}")
    if not client.health():
        print("FAIL server is not reachable; is it running on that address?")
        return 1
    print("     OK   server reachable")

    steps = (
        ("chat", step_chat),
        ("structured", step_structured),
        ("tool loop", step_tool_loop),
        ("reasoning", step_reasoning),
        ("async tool loop", lambda c: step_async_tool_loop(client.base_url, args.timeout)),
        ("stream tool loop", step_stream_tool_loop),
    )
    failures = 0
    for name, run_step in steps:
        try:
            run_step(client)
        except (ClientError, Exception) as exc:  # noqa: BLE001 - report and continue
            _fail(name, exc)
            failures += 1

    total = len(steps)
    print(f"\n{total - failures}/{total} steps passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
