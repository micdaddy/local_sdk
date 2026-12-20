# local-sdk

Minimal client for a local OpenAI-compatible inference server at
`http://localhost:8080/v1`. No runtime dependencies.

## What's Inside

- **Zero-Dependency Client** â€” Sync, async, streaming, structured JSON auto-repair, and multi-endpoint failover using only Python 3.10+ stdlib.
- **Multi-Agent & DAG Orchestration** â€” Autonomous tool-calling loops, duplicate-call circuit breakers, checkpointing, and parallel task graphs.
- **MCP & Local Tools** â€” Built-in Model Context Protocol client/server support alongside sandboxed workspace file, shell, and diff tools.
- **Semantic & Multimodal Search** â€” Local vector embeddings (`LocalIndex`), audio transcription, and vision captioning pipelines.
- **Live Web Dashboard** â€” Real-time browser UI with run cancellation, token/step budgets, checkpoint inspection, and media controls.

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
print(response.content)
```

## Models

| Model | Aliases | Reasoning |
| --- | --- | --- |
| `qwen4` | `qwen-4` | no |
| `qwen4-think` | `qwen-4-think`, `qwen4-thinking` | yes |
| `gemma4` | `gemma-4` | no |
| `qwen3.5-9b` | `qwen3.5`, `qwen3_5_9b` | no |
| `qwen3-8b` | `qwen3`, `qwen3_8b` | no |
| `qwen4-full` | `qwen-4-full`, `qwen4-large` | yes |
| `qwen-coder` | `qwen2.5-coder`, `qwen3-coder`, `coder` | no |
| `phi4-mini` | `gemma3-4b`, `qwen3-4b`, `mini` | no |

Aliases resolve to the same model, so config files and call sites can use
whichever name they already have.

## Plug-and-Play Models

New models work automatically with tools and `PlannerWorkerOrchestrator` workflows without editing Python code. `local_sdk` auto-loads `./models.json` (or `LOCAL_SDK_MODELS_FILE`) at startup and can discover live models from `/v1/models`:

```bash
# Register a new model and persist it to models.json
python -m local_sdk add-model qwen4.5-35b --aliases qwen4.5 --tags chat,code --max-tokens 8192

# Auto-discover any newly loaded models from your running inference server
python -m local_sdk discover --save
```

Optional PowerShell shortcut for your `$PROFILE`:

```powershell
function Add-LocalModel {
    param([Parameter(Mandatory)][string]$Name, [string]$Aliases = "", [string]$Tags = "chat", [switch]$Reasoning)
    $r = if ($Reasoning) { "--reasoning" } else { "" }
    python -m local_sdk add-model $Name --aliases $Aliases --tags $Tags $r
}
```

Workers routed by `task` (for example `WorkerSpec(name="coder", task="code", registry=reg)`) automatically pick up newly added models that advertise `supports_tools: true`, and support shared blackboard state (`can_read_state`, `can_write_state`), `output_schema` validation, and `max_retries` / `fallback_model` escalation.

## Routing

```python
from local_sdk import route

spec = route("chat", prefer_reasoning=True)  # -> qwen4-think
fast = route("fast")                       # -> gemma4
vision = route("vision")                   # -> gemma4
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

### Streaming tool calling

`stream_tool_loop` runs the same loop but yields `ToolStreamEvent` items as they
happen instead of waiting for the final answer:

| `event.type` | Carries |
| --- | --- |
| `reasoning` | A live `reasoning_content` delta. |
| `content` | A live content delta. |
| `tool_call` | The wire-format call before the tool runs. |
| `tool_result` | The same call after the tool returned. |
| `done` | The complete `ToolRunResult`. |

```python
from local_sdk import Client
from local_sdk.tools import ToolRegistry, stream_tool_loop

client = Client()
for event in stream_tool_loop(client, "What is 20 + 22?", ToolRegistry([add])):
    if event.type == "content":
        print(event.delta, end="", flush=True)
    elif event.type == "tool_call":
        print(f"\n[calling {event.call['function']['name']}]", flush=True)
```

Incremental `delta.tool_calls` chunks are merged by index, so a call streamed
across several chunks is dispatched once, with the full argument blob.

`async_stream_tool_loop` is the async counterpart and accepts coroutine tools
alongside plain functions:

```python
from local_sdk import AsyncClient
from local_sdk.tools import ToolRegistry, async_stream_tool_loop


async def main():
    async with AsyncClient() as client:
        async for event in async_stream_tool_loop(
            client, "What is 6 * 7?", ToolRegistry([multiply])
        ):
            if event.type == "done":
                print(event.result.content)


asyncio.run(main())
```

Both raise `ToolStreamLimitExceeded` when the model keeps asking for tools past
`max_steps`.

## New in v0.8.0

- **Embeddings & cosine similarity** â€” `Client.embed()` / `AsyncClient.embed()`
  return an `EmbedResult` with per-text vectors, and `cosine_similarity(a, b)`
  scores two vectors. The CLI exposes the same:

  ```python
  from local_sdk import Client, cosine_similarity

  result = Client().embed(["cats are warm", "kittens nap"])
  score = cosine_similarity(*result.embeddings)
  ```

  ```bash
  python -m local_sdk embed "cats are warm" "kittens nap"   # add --json for the raw response
  ```

- **Multi-server endpoint pool & failover** â€” pass `base_urls=[...]` (or set
  `LOCAL_SDK_BASE_URLS` as a comma-separated list, or `--base-urls` on the CLI)
  and requests automatically fail over to the next server when one is
  unreachable. `client.active_base_url` reports the endpoint currently in use:

  ```python
  client = Client(base_urls=["http://gpu-a:8080/v1", "http://gpu-b:8080/v1"])
  python -m local_sdk --base-urls http://gpu-a:8080/v1,http://gpu-b:8080/v1 health
  ```

- **Structured output auto-repair** â€” `Client.structured()` /
  `AsyncClient.structured()` accept `max_retries: int = 1`; when the reply
  fails JSON parsing or schema validation, the error is fed back to the model
  and the request retried (single-shot behaviour with `max_retries=0`).

- **Inline diff diagnostics in workspace agent edits** â€” the `edit_file` and
  `write_file` tools return inline unified-diff diagnostics for each change, so
  agents (and orchestrator workers) can see and react to their own edits.

## New in v1.0.0

- **Multimodal Media Pipeline** â€” `local_sdk/media.py` now exposes `probe_media`, `index_media`, `transcribe_audio`, Gemma 4 vision captioning, and `LocalIndex` timestamp-based search.
- **Web Dashboard Media Controls** â€” `/api/media/probe`, `/api/media/ingest`, `/api/media/search` and `Probe/Ingest/Search` buttons in `dashboard.html`.
- **Loop & CLI Reliability** â€” duplicate-tool-call circuit breaker across sync/async/stream loops and live orchestrate progress output.

### Local Multimodal Media Pipeline

`python -m local_sdk media` provides a minimal CLI for probe, ingest, frame extraction, captioning, and indexing:

- **probe_media** (via `ffprobe`): inspect duration, resolution, codecs.
- **media ingest** (via `index_media`): fetch, extract frames, caption, summarize, and index a media source.
- **index_media** (via `ffprobe` + `Gemma 4` vision): frame-level captioning, timeline summary, and vector indexing.

```bash
python -m local_sdk media probe demo.mp4
python -m local_sdk media ingest demo.mp4 --interval 10
```

Includes optional local `whisper` audio transcription (`transcribe_audio`), and auto-registers `probe_media` and `index_media` in `build_workspace_registry`().

## MCP (Model Context Protocol)

`StdioMCPClient` spawns a local stdio MCP server subprocess over newline-delimited JSON-RPC 2.0, discovers its tools, and registers them into `ToolRegistry` with zero runtime dependencies:

```python
from local_sdk import Client, StdioMCPClient, ToolRegistry, run_tool_loop

registry = ToolRegistry()
with StdioMCPClient(["python", "-u", "my_mcp_server.py"]) as mcp:
    mcp.register_into(registry, prefix="mcp_")
    run = run_tool_loop(Client(), "List the files in this workspace.", registry)
    print(run.content)
```

## Orchestration

`PlannerWorkerOrchestrator` uses a reasoning model (`route("chat", prefer_reasoning=True)` by default) to break a goal into ordered steps and delegates each step to a specialist `WorkerSpec` with its own model and scoped tools:

```python
from local_sdk import Client, PlannerWorkerOrchestrator, WorkerSpec

workers = [
    WorkerSpec(name="researcher", description="Gathers workspace facts.", model="gemma4", registry=registry),
    WorkerSpec(name="writer", description="Summarises findings clearly.", model="qwen4"),
]

orch = PlannerWorkerOrchestrator(Client(), workers)
result = orch.run("Inspect the workspace files and summarise this project.")
print(result.answer)
```

### Checkpoint & Session Resume

Pass `checkpoint_path` to `run()` or `async_run()` to persist `plan`, completed `StepResult`s, and shared `state` atomically after each DAG wave. Interrupted runs can be resumed with `resume()` / `async_resume()` without re-running completed steps:

```python
orch = PlannerWorkerOrchestrator(Client(), workers)
result = orch.run("Audit all modules and write a summary.", checkpoint_path=".checkpoints/audit.json")

# If interrupted mid-run, resume from the last completed wave:
result = orch.resume(".checkpoints/audit.json")
```

The same behaviour is available from the CLI via the `orchestrate` subcommand, which wires `explorer`, `coder`, and `writer` specialist workers over a shared `build_workspace_registry`:

```bash
# Plan and run a goal, saving a checkpoint after each wave:
python -m local_sdk orchestrate "audit the repo" --checkpoint .checkpoints/audit.json

# Resume an interrupted run from the checkpoint (no goal needed):
python -m local_sdk orchestrate --resume .checkpoints/audit.json

# Options: --planner-model, --worker-model, --edit (allow file edits), --quiet (no progress events)
python -m local_sdk orchestrate "fix failing tests" --edit --quiet --planner-model qwen4-think
```

## CLI & Environment Configuration

`Client` and `AsyncClient` automatically read `LOCAL_SDK_BASE_URL` (default `http://localhost:8080/v1`) and `LOCAL_SDK_API_KEY` from the environment, making it seamless to target a remote GPU host over Tailscale:

```bash
export LOCAL_SDK_BASE_URL=http://100.x.y.z:8080/v1
python -m local_sdk health
python -m local_sdk models
python -m local_sdk chat "Explain TCP in one paragraph." --model gemma4
```

## Workspace Agent & Reusable Tools

`build_workspace_registry` exposes a ready-to-use set of workspace inspection and verification tools (`repo_map`, `read_symbol`, `read_file`, `search_text`, `git_inspect`, `run_verify`, plus opt-in `edit_file` and `write_file` when `allow_edit=True`) that can be shared across any `WorkerSpec` or run directly from the CLI:

```bash
# Read-only workspace inspection with any registered or discovered model
python -m local_sdk agent "Inspect local_sdk/models.py and summarise edge cases"
python -m local_sdk agent -m qwen4-think --show-reasoning "Audit the latest git diff"

# Opt-in edit + verification mode
python -m local_sdk agent --edit "Update docstrings and run run_verify"
```

Reuse the same toolset across specialist workers in `PlannerWorkerOrchestrator`:

```python
from local_sdk import Client, PlannerWorkerOrchestrator, WorkerSpec, build_workspace_registry

tools = build_workspace_registry(allow_edit=True)
workers = [
    WorkerSpec(name="explorer", task="fast", registry=tools, allowed_tools=["repo_map", "read_symbol", "search_text"]),
    WorkerSpec(name="coder", task="code", registry=tools, allowed_tools=["read_symbol", "edit_file", "run_verify"]),
]
result = PlannerWorkerOrchestrator(Client(), workers).run("Find and fix edge cases in models.py")
```

## Local Semantic Code Search (LocalIndex)

`LocalIndex` builds a stdlib-only vector index over your code using the local
embeddings server, with incremental updates (unchanged chunks are not
re-embedded) and atomic JSON persistence:

```python
from local_sdk import Client
from local_sdk.index import LocalIndex

index = LocalIndex(client=Client())
index.index_directory(".", extensions=(".py", ".md"), chunk_lines=80, overlap=15)
index.save(".local_sdk_index.json")

index = LocalIndex.load(".local_sdk_index.json")
for hit in index.search("where is failover handled?", top_k=5):
    print(hit.chunk.path, hit.chunk.start_line, hit.score)
```

The same workflow is available from the CLI:

```bash
# Build or incrementally update the index (default output: .local_sdk_index.json)
python -m local_sdk index . --output .local_sdk_index.json

# Semantic search over a saved index
python -m local_sdk search "where is failover handled?" --top-k 5
```

Workspace agent integration: when `.local_sdk_index.json` exists in the
workspace root (or an explicit `index_path` is passed),
`build_workspace_registry()` automatically registers a `semantic_search` tool,
so agents and orchestrator workers can query the index alongside `search_text`
and friends.

## Local Web Dashboard (`python -m local_sdk ui`)

Launch the zero-dependency browser dashboard to inspect your model catalog, trigger cross-drive scans or `/v1/models` discovery, stream workspace agent or multi-worker orchestrator runs over SSE, and monitor real-time tokens/sec and latency telemetry:

```bash
python -m local_sdk ui
# Custom host/port or headless mode:
python -m local_sdk ui --host 127.0.0.1 --port 8090 --no-browser
```

New in v0.7.0:

- **Cooperative run cancellation** â€” the Stop button aborts the browser fetch
  via `AbortController` and posts `POST /api/cancel` with the run's
  `X-Run-Id`; the server sets that run's cancellation flag and the SSE stream
  stops at its next event with a final `cancelled` event.
- **Saved-checkpoints dropdown (Orchestrate mode)** â€” `GET /api/checkpoints`
  scans `.checkpoints/*.json` (or `LOCAL_SDK_CHECKPOINT_DIR`) and lists each
  checkpoint's goal and completed-step count, so interrupted runs can be
  resumed straight from the browser without re-running finished steps.

New in v0.10.0:

- **Inline Workspace Edit Diff Viewer** â€” when `edit_file` or `write_file`
  modifies workspace files during a streamed run, color-coded unified diff
  cards (`+`/`-`/`@@` hunks) appear live in the dashboard event stream, so you
  can watch exactly what the agent changed without opening a separate viewer.
- **Per-Run Token & Step Budget Caps** â€” the dashboard toolbar exposes
  `max_steps` (1..50) and `max_tokens` (64..32768) controls that are forwarded
  in the `/api/run` payload, letting you cap any single agent or orchestrator
  run before it consumes unbounded time or tokens.
- **Interactive Checkpoint Step Inspector** â€” selecting a saved checkpoint in
  Orchestrate mode opens an inspector showing each completed step's status and
  output plus the shared blackboard state at that point, so you can review a
  checkpoint before resuming from it.

## Async MCP & Orchestration

`AsyncStdioMCPClient` mirrors `StdioMCPClient` on top of `asyncio.to_thread`, and `PlannerWorkerOrchestrator` supports both live `on_event` progress callbacks (`OrchestrationEvent`) and `await orch.async_run(...)`:

```python
import asyncio
from local_sdk import AsyncClient, AsyncStdioMCPClient, PlannerWorkerOrchestrator, ToolRegistry, WorkerSpec

async def main():
    registry = ToolRegistry()
    async with AsyncStdioMCPClient(["python", "-u", "my_mcp_server.py"]) as mcp:
        await mcp.register_into(registry, prefix="mcp_")
        workers = [
            WorkerSpec(name="researcher", description="Uses MCP tools.", task="fast", registry=registry),
            WorkerSpec(name="writer", description="Summarises findings.", model="qwen4"),
        ]
        orch = PlannerWorkerOrchestrator(AsyncClient(), workers)
        result = await orch.async_run("Inspect the workspace.", on_event=lambda e: print(e.type, e.model))
        print(result.answer)

asyncio.run(main())
```

See `CONVENTIONS.md` before contributing.

## Cross-Platform CLI & Window Management (`tools/`)

This repository includes zero-dependency cross-platform utilities (`tools/ai_tools.py`, `tools/Microsoft.PowerShell_profile.ps1`, `tools/ai_shell.sh`, and `tools/SnapPowerShellAgentTop.ahk`) mirrored between `E:\_LOCAL_AI_SDK\tools` and `~/.local_sdk`.

### Custom Shell Commands (Windows, Linux & macOS)

| Command | Description |
| :--- | :--- |
| `Start-Router` | Auto-discovers `_LOCAL_AI_SDK` and starts `router.py` on port `8080`. |
| `sts` | Displays GPU VRAM usage (NVIDIA/AMD/Apple Silicon), System RAM spillover, active AI processes, and port `8080` status. |
| `clr` | Stops finished portrait-top agent windows, cleans up orphaned engines/routers, and closes idle terminal windows while keeping your live router and VRAM warm. |
| `rst` | Full reset: stops all agents, routers, and engines, unloads VRAM and CPU spillover RAM, removes stale `.git/index.lock` files, and closes extra terminal windows. |
| `sdk` | Auto-discovers and jumps straight into `_LOCAL_AI_SDK` across drives/mounts. |
| `syncTools` | Mirrors `$PROFILE`, AutoHotkey watcher, `ai_tools.py`, and `ai_shell.sh` between `~/.local_sdk` and `_LOCAL_AI_SDK\tools`. |
| `qr` | Prints your LAN IPv4 URL and a terminal Unicode QR code for mobile testing (`qr 8090`). |
| `mycmds` | Prints the command cheat sheet in your terminal. |
| `Sync-Extensions` | Safely syncs unpacked browser extensions (`deal-scraper`, `steam-deals-radar`, `pokemarket`) across mounted drives using newest-file detection and non-destructive `/E /XO` rules. |

### Automatic Portrait Monitor Tiling (Windows / AutoHotkey v2)
- **`SnapPowerShellAgentTop.ahk`** automatically detects when a new `aider` or `local_sdk` agent session starts:
  - Snaps the active agent prompt window flush to the **top half** of your portrait monitor (`DwmGetWindowAttribute` border-adjusted).
  - Snaps the backend router/engine window flush to the **bottom half** of your portrait monitor.
  - Prunes older duplicate router/engine instances while keeping unrelated terminal windows untouched.

### Setup on Another Machine

#### Windows (PowerShell)
1. Copy `tools/ai_tools.py` to `$HOME\.local_sdk\ai_tools.py`.
2. Copy `tools/Microsoft.PowerShell_profile.ps1` into your `$PROFILE` path (`notepad $PROFILE`) and reload with `. $PROFILE`.
3. *(Optional)* Copy `tools/SnapPowerShellAgentTop.ahk` into `shell:startup` (requires [AutoHotkey v2](https://autohotkey.com)) for automatic portrait-monitor top/bottom window tiling.

#### Linux & macOS (Bash / Zsh)
1. Clone or copy this repository onto your machine and run the bundled installer:
   ```bash
   bash tools/install_unix.sh
   ```
2. Reload your shell configuration (`source ~/.bashrc` on Linux or `source ~/.zshrc` on macOS) and run `mycmds` or `sts` to verify GPU/RAM detection.

## Mobile Preview & PWA (`apps/mobile_hud` & `tools/mobile_qr.py`)
- **Zero-Dependency QR Generator (`tools/mobile_qr.py` / `qr <port>`)**: Detects your LAN IPv4 address and prints a terminal Unicode QR code for instant phone testing.
- **Mobile PWA (`apps/mobile_hud/serve.py`)**: Serves a touch-friendly mobile HUD on `:8085` with `/api/*` proxy to `Start-Router` (`:8080`) and automatic QR code output.
- **Touch Device Presets (`tools/visual_critique.py --device`)**: Supports `iphone-14` (`390x844`), `pixel-8` (`412x915`), and `ipad-mini` (`744x1133`) with `hasTouch: true`.

## License
This project is licensed under the [MIT License](LICENSE).

## Playwright + Gemma-4 Visual Critique (tools/visual_critique.py)

Capture desktop (1440x900) and mobile (390x844) screenshots via portable Playwright and run automated Gemma-4 UI critique:

```bash
python tools/visual_critique.py http://127.0.0.1:8090 --viewport both
```

`build_workspace_registry()` also auto-registers the `visual_critique(url, focus="", viewport="both")` tool whenever `tools/visual_critique.py` is available.

## System Guardrails & Redundancy Docs

### Chunked-Write Rule (<80 Lines Per Write)

When writing files via `write_file`, use chunked writes: split content into
sections of <80 lines each, writing sequentially. This prevents long writes
from blocking or timing out.

**Example:**
```python
# Write content in chunks of ~80 lines
chunked = [content[i:i+80] for i in range(0, len(content), 80)]
for chunk in chunked:
    write_file(path, chunk)
```

### 3-Tier Redundancy, Failover, Auto-Compaction Guardrail

This 3-tier approach ensures reliability across all orchestrator runs:

1. **Tier 1 (Primary)**: Use the configured primary model for all operations.
2. **Tier 2 (Fallback)**: If Tier 1 fails (e.g., timeout, error), automatically
   retry with the fallback model (if configured).
3. **Tier 3 (Auto-Compaction)**: If context overflow is detected (e.g., n_ctx
   limit), compact older tool messages (truncate to 320 chars, add marker) and
   slide the history window (keep last 12 messages max). Re-trigger the chat
   request with the compacted history.

### Tool Loop Limits

- `max_steps`: Default 8, configurable per worker.
- `max_retries`: Default 1, configurable per worker.
- `max_revisions`: Default 2 (for reviewers), configurable per worker.
- Duplicate tool calls: Circuit breaker at 3 attempts.

### Streaming & Async

- `stream_tool_loop` yields `(content_delta, reasoning_delta)` tuples.
- `async_stream_tool_loop` is the async counterpart.
- Both raise `ToolStreamLimitExceeded` when exceeding `max_steps`.

### Checkpoint & Resume

- Pass `checkpoint_path` to `run()` or `async_run()` to persist `plan`,
  completed `StepResult`s, and shared `state` atomically.
- Interrupted runs can resume with `resume()` / `async_resume()` without
  re-running completed steps.

### Pre-flight State Verification (Baseline Auditing)

- **Inspect Before Mutating**: Always run read-only state checks (`git status -s`, `git log -n 5 --oneline`, `git diff`, and `Select-String` on target function signatures) before editing code or launching agents so changes never collide with uncommitted work or break existing contracts.
- **Green Baseline First**: Verify `ruff check local_sdk tests` and `pytest -q` pass before and after every edit.
- **No Unverified Assumptions**: Never guess CLI file names, model IDs, or function signaturesâ€”query `/v1/models` and inspect actual source files first.

### Multimodal Model Chaining (VLM-to-LLM)

- **Modality Routing**: Route visual/video keyframes to a Vision-Language Model (`gemma4` with `mmproj`) for structured technical breakdown, then pipe that text output into a reasoning/code LLM (`qwen3.5-9b` / `qwen4`) for architectural synthesis and implementation.
- **Full-Budget Artifact Output**: Use `max_tokens=4096` and persist multi-stage synthesis outputs directly to Markdown files so long breakdowns never truncate in terminal buffers.

## Mandatory Visual Inspection Milestone Gate

Every UI, web dashboard, terminal HUD, or sprite/shader change **must** pass visual inspection before committing or pushing:

1. **Web UI (`local_sdk/dashboard.html` & web views):**
   - Run `PYTHONPATH=. python tools/visual_critique.py http://127.0.0.1:8090 --viewport both` (or `vcheck` in PowerShell) to capture desktop (`1440x900`) and mobile (`390x844`) Playwright screenshots and run Gemma 4 vision critique.
   - Persist the full critique artifact to `tmp/visual_inspection_report.md` and resolve any layout, clipping, contrast, or overflow defects prior to commit.
2. **Terminal GUIs (`Aider-Agent` & `Engine-Monitor`):**
   - Reload `Start-Router` and execute a live `qwen` smoke run to visually confirm zero ghost frames, clean viewport clamping, and crisp 32-bit truecolor rendering.

## Architecture & Cross-Platform Ethos

* **Core Logic in Zero-Dependency Python:** All inference clients, model routers, agent loops, and tool schemas live in pure Python 3.10+ stdlib so the core SDK runs anywhere without external package friction.
* **Cross-Platform PowerShell (`pwsh`) Glue:** Use PowerShell 7+ for environment bootstrapping, CLI launchers, health checks, and multi-node SSH orchestration across Windows, Linux, and macOS.
* **OS-Agnostic Scripting Rules:**
  * Use full cmdlets (`Get-ChildItem`, `Get-Content`, `Invoke-RestMethod`) instead of Unix-conflicting aliases (`ls`, `cat`, `curl`).
  * Branch platform-specific paths (like `venv\Scripts\python.exe` vs `venv/bin/python`) using `$IsWindows`, `$IsLinux`, and `$IsMacOS`.
  * Emit structured JSON (`| ConvertTo-Json -Compress`) from shell tools so local LLMs parse outputs cleanly without burning tokens.

## OPSEC & Network Isolation Standard
- **Loopback-Only Default:** All HTTP servers, routers (8080), dashboards (8090), and mobile_hud must bind strictly to 127.0.0.1 unless --lan or --host is explicitly passed.
- **Authenticated Remote Access:** Any --lan or Tailscale listener must enforce a bearer token (X-HUD-Token or Authorization: Bearer) and never expose unauthenticated endpoints on  .0.0.0.
- **Host Firewall Backstop:** Keep Block-LocalAI-Inbound (TCP 8000-8999) active on client machines; on dedicated AI hosts, allow 8080/8090 strictly on the Tailscale or trusted LAN interface.
