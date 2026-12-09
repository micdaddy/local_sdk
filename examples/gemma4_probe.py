"""Quick live capability probe for gemma4 (chat, structured output, tool calling)."""

import os
import time

from pydantic import BaseModel

from local_sdk import Client, ToolRegistry, run_tool_loop


class CityFact(BaseModel):
    city: str
    country: str
    population_millions: float


def multiply(a: int, b: int) -> int:
    """Multiply two integers."""
    return a * b


def main() -> None:
    base_url = os.getenv("LOCAL_SDK_BASE_URL", "http://localhost:8080/v1")
    client = Client(base_url=base_url)

    print("=== 1. Available server models ===")
    print(client.list_models())

    print("\n=== 2. Chat & latency (gemma4) ===")
    t0 = time.perf_counter()
    res = client.chat([{"role": "user", "content": "Reply with one word: ready."}], model="gemma4")
    dt = time.perf_counter() - t0
    print(f"model={res.model} ({dt:.2f}s): {res.content!r}")

    print("\n=== 3. Structured output (gemma4) ===")
    fact = client.structured(
        "Give a fact about Tokyo.",
        CityFact,
        model="gemma4",
    )
    print("parsed:", fact)

    print("\n=== 4. Tool calling (gemma4) ===")
    run = run_tool_loop(
        client,
        "What is 17 * 23? Use the multiply tool.",
        ToolRegistry([multiply]),
        model="gemma4",
    )
    print(f"steps={run.steps}, answer={run.content!r}")


if __name__ == "__main__":
    main()
