# local-sdk

Minimal client for a local OpenAI-compatible inference server at
`http://localhost:8080/v1`. No runtime dependencies.

## Install

```bash
pip install -e ".[dev]"
```

## Use

```python
from local_sdk import Client

client = Client()
response = client.chat(
    [{"role": "user", "content": "Explain TCP in one paragraph."}],
    model="qwen4",
)
print(response["choices"][0]["message"]["content"])
```

## Models

| Model | Aliases | Reasoning |
| --- | --- | --- |
| `qwen4` | `qwen-4` | no |
| `qwen4-think` | `qwen-4-think`, `qwen4-thinking` | yes |
| `gemma4` | `gemma-4` | no |
| `qwen3.5-9b` | `qwen3.5`, `qwen3_5_9b` | no |
| `qwen3-8b` | `qwen3`, `qwen3_8b` | no |

Aliases resolve to the same model, so config files and call sites can use
whichever name they already have.

## Routing

```python
from local_sdk import route

spec = route("chat", prefer_reasoning=True)  # -> qwen4-think
```

`route()` picks by registry tags and falls back to `qwen4` when nothing matches.

## Streaming

```python
for delta in client.stream("Write a haiku about caching."):
    print(delta, end="", flush=True)
```

## AsyncClient

`AsyncClient` mirrors `Client` on top of `asyncio.to_thread`, so the blocking
`urllib` transport never stalls the event loop and no third-party HTTP stack is
needed. It is also an async context manager that closes the underlying
connections on exit.

```python
import asyncio
from local_sdk import AsyncClient


async def main():
    async with AsyncClient() as client:
        result = await client.chat(
            [{"role": "user", "content": "Explain TCP in one paragraph."}],
            model="qwen4",
        )
        print(result.content)


asyncio.run(main())
```

`chat`, `complete`, `structured`, `vision`, `list_models` and `health` are all
awaitable. `stream` is an async generator yielding the same
`(content_delta, reasoning_delta)` tuples as the sync client:

```python
async for content, reasoning in client.stream("Write a haiku about caching."):
    print(content, end="", flush=True)
```

## Tool calling

Register plain Python callables and let the SDK run the tool-calling loop:

```python
from local_sdk import Client
from local_sdk.tools import ToolRegistry, run_tool_loop


def add(a: int, b: int) -> int:
    """Add two integers.

    :param a: the first addend
    :param b: the second addend
    :returns: the sum
    """
    return a + b


client = Client()
run = run_tool_loop(client, "What is 20 + 22?", ToolRegistry([add]))
print(run.content)
```

`run_tool_loop` sends the registry's JSON schemas as `tools`, executes every
`tool_calls` entry the model returns, feeds the results back as `role: "tool"`
messages, and repeats until the model answers or `max_steps` (default 8) is
exhausted. It returns a `ToolRunResult` with `content`, `reasoning`, `model`,
`steps`, `calls` and `raw`.

### ChatResult

`Client.chat` returns a `ChatResult` dataclass:

| Field | Description |
| --- | --- |
| `content` | The assistant's text reply. |
| `reasoning` | `reasoning_content` from reasoning models. |
| `model` | The model that answered. |
| `tool_calls` | Raw tool-call objects the model requested (empty when none). |
| `raw` | The full parsed server response. |

`tool_calls` is populated straight from the server payload, so you can inspect
or execute calls yourself instead of using `run_tool_loop`:

```python
result = client.chat([{"role": "user", "content": "What is 20 + 22?"}])
for call in result.tool_calls:
    print(call["function"]["name"], call["function"]["arguments"])
```

### Async tool calling

`async_run_tool_loop` is the async counterpart. Registered callables may be
plain functions or coroutine functions: sync ones are dispatched on a worker
thread so a slow tool cannot block the event loop.

```python
from local_sdk import AsyncClient
from local_sdk.tools import ToolRegistry, async_run_tool_loop


async def multiply(a: int, b: int) -> int:
    """Multiply two integers.

    :param a: the first factor
    :param b: the second factor
    :returns: the product
    """
    return a * b


async def main():
    async with AsyncClient() as client:
        run = await async_run_tool_loop(
            client, "What is 6 * 7?", ToolRegistry([multiply])
        )
        print(run.content)


asyncio.run(main())
```

It returns the same `ToolRunResult` as `run_tool_loop`.

See `CONVENTIONS.md` before contributing.
