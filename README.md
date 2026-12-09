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

See `CONVENTIONS.md` before contributing.
