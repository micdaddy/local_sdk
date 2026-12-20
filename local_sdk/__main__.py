"""Command-line interface for ``python -m local_sdk``."""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import List, Optional

from local_sdk.agent import build_workspace_registry, run_workspace_agent
from local_sdk.client import Client, ClientError
from local_sdk.index import LocalIndex
from local_sdk.models import (
    ModelSpec,
    auto_model_roots,
    default_models_file,
    discover_models,
    list_models,
    register_model,
    save_model_to_file,
    scan_model_paths,
)
from local_sdk.orchestrator import (
    OrchestrationEvent,
    PlannerWorkerOrchestrator,
    WorkerSpec,
)


def _find_comfyui_python() -> Path:
    """Find ComfyUI's Python interpreter dynamically.

    Searches in this order:
    1. COMFYUI_PYTHON environment variable (if set)
    2. ComfyUI/venv/Scripts/python.exe (Windows) or ComfyUI/venv/bin/python (POSIX)
       across all mounted drive roots (C:, D:, /, etc.)
    3. ComfyUI/Scripts/python.exe (Windows) or ComfyUI/bin/python (POSIX)
    4. ComfyUI/venv/bin/python (POSIX) or ComfyUI/venv/Scripts/python.exe (Windows)
    5. Path.home()/local_sdk/scripts/python (fallback)

    Returns the path to the Python executable or an empty Path if not found.
    """
    import sys

    env_path = os.environ.get("COMFYUI_PYTHON")
    if env_path:
        return Path(env_path)

    # Define platform-specific path patterns
    if sys.platform.startswith("win"):
        win_patterns = [
            "ComfyUI/venv/Scripts/python.exe",
            "ComfyUI/Scripts/python.exe",
            "ComfyUI/venv/bin/python.exe",
            "ComfyUI/bin/python.exe",
        ]
    else:
        posix_patterns = [
            "ComfyUI/venv/bin/python",
            "ComfyUI/Scripts/python",
            "ComfyUI/venv/Scripts/python",
            "ComfyUI/bin/python",
        ]

        # On POSIX, also check common venv locations
        if sys.platform == "darwin":
            # macOS - check common venv locations
            home = Path.home()
            for pattern in posix_patterns:
                for root in ["/", home]:
                    for pattern_variant in [
                        f"{root}/{pattern}",
                        f"{root}/opt/homebrew/{pattern}",
                    ]:
                        p = Path(pattern_variant)
                        if p.exists():
                            return p

        for root in [Path("/"), Path.home()]:
            for pattern in posix_patterns:
                p = root / pattern
                if p.exists():
                    return p

    # Windows-specific drive search
    if sys.platform.startswith("win"):
        import ntpath

        for root_dir in [
            "C:",
            "D:",
            "E:",
            "F:",
            "G:",
            "H:",
            "I:",
            "J:",
            "K:",
            "L:",
            "M:",
            "N:",
            "O:",
            "P:",
            "Q:",
            "R:",
            "S:",
            "T:",
            "U:",
            "V:",
            "W:",
            "X:",
            "Y:",
            "Z:",
        ]:
            for pattern in win_patterns:
                ntpath.normpath(root_dir + "/" + pattern)
                p = Path(root_dir) / pattern
                if p.exists():
                    return p

    # Final fallback: Path.home()/local_sdk/scripts/python
    fallback = Path.home() / "local_sdk" / "scripts" / "python"
    if fallback.exists():
        return fallback

    return Path()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m local_sdk",
        description="CLI for local OpenAI-compatible inference servers.",
    )
    parser.add_argument("--base-url", default=None, help="Override LOCAL_SDK_BASE_URL.")
    parser.add_argument(
        "--base-urls",
        default=None,
        help="Comma-separated failover URLs; overrides LOCAL_SDK_BASE_URLS.",
    )
    parser.add_argument("--api-key", default=None, help="Override LOCAL_SDK_API_KEY.")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("health", help="Check server health and target URL.")
    sub.add_parser("models", help="List live server models and local registry entries.")

    say_p = sub.add_parser("say", help="Synthesize speech from text (zero-shot voice cloning).")
    say_p.add_argument(
        "speaker_pos", nargs="?", default=None, help="Positional speaker name (use with --text)."
    )
    say_p.add_argument(
        "text_pos",
        nargs="?",
        default=None,
        help="Positional text to synthesize (use with --speaker).",
    )
    say_p.add_argument("-m", "--speaker", default=None, help="Speaker name (use with --text).")
    say_p.add_argument(
        "-t",
        "--text",
        default=None,
        help="Direct text to synthesize (use with --speaker).",
    )
    say_p.add_argument("-s", "--script", default=None, help="Path to a script file.")
    say_p.add_argument("-o", "--out", default="tmp/dialogue.wav", help="Output WAV file path.")
    say_p.add_argument(
        "-e",
        "--exaggeration",
        type=float,
        default=0.75,
        help="Exaggeration factor (default 0.75).",
    )
    say_p.add_argument("-p", "--play", action="store_true", help="Play the result after synthesis.")

    chat_p = sub.add_parser("chat", help="Send a prompt and stream the response.")
    chat_p.add_argument("prompt", help="User prompt to send.")
    chat_p.add_argument("-m", "--model", default=None, help="Model name or alias.")
    chat_p.add_argument("-s", "--system", default=None, help="Optional system prompt.")

    embed_p = sub.add_parser("embed", help="Embed text and print the vector.")
    embed_p.add_argument("text", nargs="+", help="Text(s) to embed.")
    embed_p.add_argument("-m", "--model", default=None, help="Model name or alias.")
    embed_p.add_argument("--json", action="store_true", help="Print the full JSON response.")
    add_p = sub.add_parser("add-model", help="Register a new model into models.json.")
    add_p.add_argument("name", help="Model ID exposed by the server.")
    add_p.add_argument("--aliases", default="", help="Comma-separated aliases.")
    add_p.add_argument("--tags", default="chat", help="Comma-separated routing tags.")
    add_p.add_argument("--reasoning", action="store_true", help="Mark as reasoning model.")
    add_p.add_argument("--no-tools", action="store_true", help="Disable tool routing.")
    add_p.add_argument("--max-tokens", type=int, default=None, help="Default max_tokens.")
    add_p.add_argument("--temperature", type=float, default=None, help="Default temperature.")
    add_p.add_argument("--file", default=None, help="Target JSON config path.")

    disc_p = sub.add_parser("discover", help="Auto-register live server models from /v1/models.")
    disc_p.add_argument("--save", action="store_true", help="Persist discovered models to file.")
    disc_p.add_argument("--file", default=None, help="Target JSON config path.")

    scan_p = sub.add_parser(
        "scan", help="Discover local GGUF/HF models on disk without loading them."
    )
    scan_p.add_argument("paths", nargs="*", help="Directories or GGUF files to scan.")
    scan_p.add_argument(
        "--auto", action="store_true", help="Auto-detect _MODELS folders across all drives."
    )
    scan_p.add_argument(
        "--reasoning", action="store_true", help="Mark scanned models as reasoning."
    )
    scan_p.add_argument("--save", action="store_true", help="Persist scanned models to file.")
    scan_p.add_argument("--file", default=None, help="Target JSON config path.")

    orch_p = sub.add_parser("orchestrate", help="Plan a goal into worker waves and execute them.")
    orch_p.add_argument("goal", nargs="*", help="Goal for the orchestrator.")
    orch_p.add_argument("--checkpoint", default=None, help="Path to save/resume wave checkpoints.")
    orch_p.add_argument(
        "--resume",
        default=None,
        help="Resume a checkpoint without repeating the goal.",
    )
    orch_p.add_argument("--planner-model", default=None, help="Model used for planning.")
    orch_p.add_argument("--worker-model", default=None, help="Model used by specialist workers.")
    orch_p.add_argument(
        "--edit", action="store_true", help="Allow workers to edit workspace files."
    )
    orch_p.add_argument(
        "--quiet", action="store_true", help="Suppress live wave/step progress events."
    )

    ui_p = sub.add_parser("ui", help="Serve the local web dashboard.")
    ui_p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    ui_p.add_argument("--port", type=int, default=8090, help="Bind port (default: 8090).")
    ui_p.add_argument(
        "--no-browser", action="store_true", help="Do not open the dashboard in a browser."
    )

    idx_p = sub.add_parser("index", help="Build or incrementally update the local search index.")
    idx_p.add_argument("path", nargs="?", default=".", help="Directory to index (default: cwd).")
    idx_p.add_argument(
        "--output",
        default=".local_sdk_index.json",
        help="Index file path (default: .local_sdk_index.json).",
    )
    idx_p.add_argument("-m", "--model", default=None, help="Model name or alias.")

    search_p = sub.add_parser("search", help="Semantic search over a saved index.")
    search_p.add_argument("query", help="Search query.")
    search_p.add_argument(
        "--index",
        default=".local_sdk_index.json",
        help="Index file path (default: .local_sdk_index.json).",
    )
    search_p.add_argument("--top-k", type=int, default=5, help="Number of results (default: 5).")
    search_p.add_argument("-m", "--model", default=None, help="Model name or alias.")

    agent_p = sub.add_parser("agent", help="Run a workspace inspection agent with tools.")
    agent_p.add_argument("prompt", nargs="*", help="Task or question for the agent.")
    agent_p.add_argument("-m", "--model", default="qwen4", help="Model name or alias.")
    agent_p.add_argument("--show-reasoning", action="store_true", help="Print thinking tokens.")
    agent_p.add_argument("--gui", action="store_true", help="Launch Brave WebGL2/RGBA HUD.")
    agent_p.add_argument("--no-browser", action="store_true", help="Do not launch browser window.")
    agent_p.add_argument("--port", type=int, default=8092, help="Port for --gui HUD server.")
    agent_p.add_argument(
        "--edit", action="store_true", help="Allow writing workspace files and running checks."
    )
    agent_p.add_argument(
        "--max-steps", type=int, default=50, help="Maximum tool-calling steps (default: 50)."
    )
    media_p = sub.add_parser("media", help="Probe, caption, and index local or remote video/audio.")
    media_sub = media_p.add_subparsers(dest="media_cmd", required=True)
    m_probe = media_sub.add_parser("probe", help="Inspect media streams and duration with ffprobe.")
    m_probe.add_argument("source", help="Local media file path.")
    m_ing = media_sub.add_parser(
        "ingest", help="Extract frames, caption with vision model, and index."
    )
    m_ing.add_argument("source", help="Local media file path or video URL.")
    m_ing.add_argument(
        "--index", default=None, help="Optional LocalIndex JSON file to save chunks."
    )
    m_ing.add_argument(
        "--work-dir", default=".local_sdk_media", help="Staging directory for media."
    )
    m_ing.add_argument(
        "--interval", type=float, default=10.0, help="Frame sample interval in seconds."
    )
    m_ing.add_argument("--max-frames", type=int, default=24, help="Max frames to extract.")
    m_ing.add_argument(
        "--vision-model", default="Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_P"
    )
    m_ing.add_argument("--summary-model", default="Qwen4")

    blueprint_p = media_sub.add_parser(
        "blueprint", help="Build an architectural blueprint from a video source."
    )
    blueprint_p.add_argument("source", help="Local media file path or video URL.")
    blueprint_p.add_argument(
        "-o",
        "--output",
        default=None,
        help="Output Markdown file path. Defaults to <work-dir>/tmp_fb_vid/blueprint.md.",
    )
    blueprint_p.add_argument(
        "--work-dir",
        default=".local_sdk_media",
        help="Staging directory for media (default: .local_sdk_media).",
    )
    blueprint_p.add_argument(
        "--vision-model",
        default="Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_P",
        help="Vision model for frame description (default: Gemma-4-E4B...).",
    )
    blueprint_p.add_argument(
        "--summary-model",
        default="Qwen4",
        help="Summary model for architectural blueprint (default: Qwen4).",
    )
    blueprint_p.add_argument(
        "--interval",
        type=float,
        default=10.0,
        help="Frame sample interval in seconds (default: 10.0).",
    )
    blueprint_p.add_argument(
        "--max-frames",
        type=int,
        default=24,
        help="Max frames to extract (default: 24).",
    )

    voice_p = sub.add_parser("voice", help="List voice presets or synthesize local TTS audio.")
    voice_p.add_argument("text", nargs="*", help="Text to synthesize.")
    voice_p.add_argument("--voice", default="pikachu", help="Preset name from voices/presets.json.")
    voice_p.add_argument("--list", action="store_true", help="List available voice presets.")
    voice_p.add_argument("--out", default=None, help="Output WAV file path.")
    voice_p.add_argument("--play", action="store_true", help="Play WAV immediately on Windows.")
    return parser


def _split_base_urls(value: Optional[str]) -> Optional[List[str]]:
    """Split a comma-separated ``--base-urls`` value into a list."""
    if not value:
        return None
    parts = [part.strip() for part in value.split(",") if part.strip()]
    return parts or None


def _print_event(event: OrchestrationEvent) -> None:
    """Print live step prompts, tool calls, and worker output words for ``orchestrate``."""
    if event.type == "plan_ready":
        steps = event.plan or []
        print(f"plan ready ({len(steps)} steps) via {event.model}", flush=True)
        for s in steps:
            desc = (
                getattr(s, "prompt", None)
                or getattr(s, "instruction", None)
                or getattr(s, "description", "")
            )
            print(f"  - [{s.step_id}] ({s.worker}) {desc}", flush=True)
    elif event.type == "step_start" and event.step is not None:
        print(
            f"\n[{event.step.step_id}] {event.step.worker} starting via {event.model}...",
            flush=True,
        )
    elif event.type == "step_done" and event.step is not None:
        sr = event.step_result
        if sr is not None:
            for call in getattr(sr, "tool_calls", None) or []:
                args_str = json.dumps(getattr(call, "arguments", {}), ensure_ascii=False)
                err = getattr(call, "error", None)
                status = f"error: {err}" if err else "ok"
                print(
                    f"  [{event.model} -> {getattr(call, 'name', '')}({args_str})] ({status})",
                    flush=True,
                )
            out = getattr(sr, "output", "") or ""
            if out.strip():
                print(f"\n{out.strip()}\n", flush=True)
        print(f"[{event.step.step_id}] {event.step.worker} done via {event.model}", flush=True)
    elif event.type == "checkpoint_loaded":
        print(f"checkpoint loaded ({len(event.plan or [])} steps)", flush=True)
    elif event.type == "checkpoint_saved":
        print("checkpoint saved", flush=True)


def _build_orchestrator(client: Client, args: argparse.Namespace) -> PlannerWorkerOrchestrator:
    """Wire specialist workers over a shared workspace registry for ``orchestrate``."""
    registry = build_workspace_registry(allow_edit=args.edit)
    explorer_tools = ["repo_map", "read_symbol", "read_file", "search_text", "git_inspect"]
    coder_tools = ["read_symbol", "read_file", "search_text", "run_verify"]
    if args.edit:
        coder_tools.extend(["edit_file", "write_file"])
    workers = [
        WorkerSpec(
            name="explorer",
            description="Explores the workspace and gathers facts with read/search/git tools.",
            task="fast",
            model=args.worker_model,
            registry=registry,
            allowed_tools=explorer_tools,
            can_read_state=True,
            can_write_state=True,
            max_steps=getattr(args, "max_steps", 24),
        ),
        WorkerSpec(
            name="coder",
            description="Reads, edits, and verifies workspace code.",
            task="code",
            model=args.worker_model,
            registry=registry,
            allowed_tools=coder_tools,
            can_read_state=True,
            can_write_state=True,
            max_steps=getattr(args, "max_steps", 24),
        ),
        WorkerSpec(
            name="writer",
            description="Synthesises findings into a clear report.",
            task="chat",
            model=args.worker_model,
        ),
    ]
    return PlannerWorkerOrchestrator(client, workers, planner_model=args.planner_model)


def _port_open(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _ensure_agent_stack(port: int = 8092, launch_gui: bool = True) -> None:
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("LOCAL_SDK_NO_AUTOSTART"):
        return
    import shutil
    import subprocess

    sdk_root = Path(__file__).resolve().parents[1]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if not _port_open(8080) and not os.environ.get("PYTEST_VERSION"):
        roots = []
        if os.name == "nt":
            roots = [Path(f"{c}:\\") for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if Path(f"{c}:\\").exists()]  # noqa: E501
        else:
            roots.extend([Path.home(), Path("/opt"), Path("/usr/local")])
            for base in (Path("/mnt"), Path("/media")):
                try:
                    if base.is_dir():
                        roots.extend(d for d in base.iterdir() if d.is_dir())
                except OSError:
                    pass
        exe = "llama-swap.exe" if os.name == "nt" else "llama-swap"
        swap_rels = (
            f"_ENGINES/llama-swap/{exe}",
            f"_ENGINES/llama.cpp/{exe}",
            f"_TOOLS/llama-swap/{exe}",
        )
        which_swap = shutil.which("llama-swap")
        swap = Path(which_swap) if which_swap else next(
            (d / r for d in roots for r in swap_rels if (d / r).exists()), None
        )
        cfg_rel = "_MODELS/llm/llama-swap-orchestra.yaml"
        cfg = next((d / cfg_rel for d in [sdk_root, *roots] if (d / cfg_rel).exists()), None)
        if swap and cfg:
            subprocess.Popen(
                [str(swap), "--config", str(cfg), "--listen", os.environ.get("LOCAL_SDK_LISTEN", f"127.0.0.1:{os.environ.get('LOCAL_SDK_PORT', '8080')}")],  # noqa: E501
                creationflags=flags,
            )
            time.sleep(0.6)
    mon_py = sdk_root / "tools/engine_monitor.py"
    mon_port = int(os.environ.get("LOCAL_SDK_MONITOR_PORT", "8091"))
    if not _port_open(mon_port) and mon_py.exists():
        subprocess.Popen(
            [sys.executable, str(mon_py), "--port", str(mon_port)],
            cwd=str(sdk_root),
            creationflags=flags,
        )
    if launch_gui and not _port_open(port):
        subprocess.Popen(
            [sys.executable, "-m", "local_sdk", "agent", "--gui", "--port", str(port)],
            cwd=os.getcwd(),
            creationflags=flags,
        )
        time.sleep(0.6)
        from local_sdk.ui import _open_preferred_browser

        _open_preferred_browser(f"http://127.0.0.1:{port}")


def main(argv: Optional[List[str]] = None) -> int:
    """Run the ``local_sdk`` CLI and return a process exit code."""
    args = _build_parser().parse_args(argv)

    if args.command == "ui":
        from local_sdk.ui import serve

        client = Client(
            base_url=args.base_url,
            base_urls=_split_base_urls(args.base_urls),
            api_key=args.api_key,
        )
        server = serve(args.host, args.port, client=client, open_browser=not args.no_browser)
        print(f"dashboard: http://{args.host}:{args.port}/ (ctrl-c to stop)")
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            server.server_close()
        return 0

    client = Client(
        base_url=args.base_url,
        base_urls=_split_base_urls(args.base_urls),
        api_key=args.api_key,
    )

    try:
        if args.command == "say":
            spk = args.speaker_pos or args.speaker
            txt = args.text_pos or args.text
            comfy_python = _find_comfyui_python()
            if not comfy_python:
                print(f"Warning: ComfyUI Python not found at {comfy_python}, using current Python")
                comfy_python = Path(sys.executable)

            cmd = [
                str(comfy_python),
                "-m",
                "local_sdk.dialogue",
                "--out",
                args.out,
                "--exaggeration",
                str(args.exaggeration),
            ]
            if spk:
                cmd.extend(["--speaker", spk])
            if txt:
                cmd.extend(["--text", txt])
            if args.script:
                cmd.extend(["--script", args.script])
            env = dict(os.environ)
            env["PYTHONPATH"] = "."
            result_path = Path(args.out)
            result_path.parent.mkdir(parents=True, exist_ok=True)
            from local_sdk.rta_exec import run_with_rta

            os.environ["PYTHONPATH"] = "."
            rc = run_with_rta(cmd, label="VOICE")
            if rc != 0:
                return rc
            if args.play:
                try:
                    import winsound

                    winsound.PlaySound(str(result_path), winsound.SND_FILENAME)
                except ImportError:
                    pass
            return 0

        if args.command == "health":
            ok = client.health()
            status = "ok" if ok else "unreachable"
            print(f"{client.active_base_url}: {status}")
            return 0 if ok else 1

        if args.command == "models":
            print(f"Target: {client.active_base_url}")
            live = [m.get("id", "") for m in client.list_models()]
            print("Server models:", ", ".join(live) if live else "(none)")
            registered = [f"{s.name} ({', '.join(s.tags)})" for s in list_models()]
            print("Registry:", "; ".join(registered))
            return 0

        if args.command == "index":
            output = Path(args.output)
            if output.exists():
                index = LocalIndex.load(output, client=client, model=args.model)
            else:
                index = LocalIndex(client=client, model=args.model)
            added = index.index_directory(args.path)
            index.save(output)
            print(f"indexed {added} new chunk(s); {len(index.chunks)} total -> {output}")
            return 0

        if args.command == "search":
            index_path = Path(args.index)
            if not index_path.exists():
                print(
                    f"error: index file not found: {index_path} "
                    "(run 'python -m local_sdk index' first)",
                    file=sys.stderr,
                )
                return 1
            index = LocalIndex.load(index_path, client=client, model=args.model)
            hits = index.search(args.query, top_k=args.top_k)
            if not hits:
                print("no matches")
                return 0
            for hit in hits:
                snippet = " ".join(hit.chunk.text.split())[:200]
                loc = f"{hit.chunk.path}:{hit.chunk.start_line}-{hit.chunk.end_line}"
                print(f"{loc} [{hit.score:.4f}] {snippet}")
            return 0

        if args.command == "chat":
            kwargs = {}
            if args.model:
                kwargs["model"] = args.model
            if args.system:
                kwargs["system"] = args.system
            for delta in client.stream(args.prompt, **kwargs):
                if isinstance(delta, tuple):
                    content, _reasoning = delta
                    print(content, end="", flush=True)
                else:
                    print(delta, end="", flush=True)
            print()
            return 0

        if args.command == "embed":
            result = client.embed(args.text, model=args.model)
            if args.json:
                print(json.dumps(result.raw, indent=2))
                return 0
            for index, vector in enumerate(result.embeddings):
                preview = ", ".join(f"{value:.4f}" for value in vector[:8])
                if len(vector) > 8:
                    preview += ", ..."
                print(f"[{index}] model={result.model} dimensions={len(vector)}")
                print(f"    [{preview}]")
            return 0
        if args.command == "add-model":
            aliases = tuple(a.strip() for a in args.aliases.split(",") if a.strip())
            tags = tuple(t.strip() for t in args.tags.split(",") if t.strip()) or ("chat",)
            spec = ModelSpec(
                name=args.name,
                aliases=aliases,
                reasoning=args.reasoning,
                default_max_tokens=args.max_tokens,
                default_temperature=args.temperature,
                tags=tags,
                supports_tools=not args.no_tools,
            )
            out = save_model_to_file(spec, args.file)
            print(f"Saved {spec.name} -> {out}")
            return 0

        if args.command == "discover":
            found = discover_models(client.active_base_url)
            if args.save:
                for spec in found:
                    save_model_to_file(spec, args.file)
            names = ", ".join(s.name for s in found) if found else "(none new)"
            print(f"Discovered: {names}")
            return 0
        if args.command == "scan":
            targets = list(args.paths) if args.paths else []
            if args.auto:
                targets.extend(str(p) for p in auto_model_roots())
            if not targets:
                print("error: provide one or more paths or pass --auto", file=sys.stderr)
                return 2
            found = scan_model_paths(targets)
            if args.reasoning:
                found = [
                    register_model(
                        ModelSpec(
                            name=s.name,
                            aliases=s.aliases,
                            reasoning=True,
                            default_max_tokens=s.default_max_tokens,
                            default_temperature=s.default_temperature,
                            tags=tuple(dict.fromkeys((*s.tags, "reasoning"))),
                            supports_tools=s.supports_tools,
                        )
                    )
                    for s in found
                ]
            if args.save:
                target_file = args.file or default_models_file()
                for spec in found:
                    save_model_to_file(spec, target_file)
            names = ", ".join(s.name for s in found) if found else "(none new)"
            print(f"Scanned: {names}")
            return 0
        if args.command == "orchestrate":
            if args.resume:
                orch = _build_orchestrator(client, args)
                on_event = None if args.quiet else _print_event
                result = orch.resume(args.resume, on_event=on_event)
            else:
                goal = " ".join(args.goal).strip()
                if not goal:
                    print("error: provide a goal or pass --resume", file=sys.stderr)
                    return 2
                orch = _build_orchestrator(client, args)
                on_event = None if args.quiet else _print_event
                result = orch.run(goal, on_event=on_event, checkpoint_path=args.checkpoint)
            print(result.answer)
            print(result.summary())
            return 0

        if args.command == "voice":
            from dataclasses import asdict

            from local_sdk.voice import list_voices, synthesize_speech

            if args.list:
                print(json.dumps(list_voices(), indent=2))
                return 0
            msg = " ".join(args.text).strip()
            if not msg:
                print("error: text is required (or pass --list)", file=sys.stderr)
                return 2
            res = synthesize_speech(msg, voice=args.voice, out_path=args.out, play=args.play)
            print(json.dumps(asdict(res), indent=2))
            return 0

        if args.command == "media":
            from local_sdk.media import index_media, probe_media, video_to_blueprint

            if args.media_cmd == "probe":
                print(json.dumps(probe_media(args.source), indent=2))
                return 0
            elif args.media_cmd == "ingest":
                res = index_media(
                    args.source,
                    work_dir=args.work_dir,
                    index_path=args.index,
                    client=client,
                    vision_model=args.vision_model,
                    summary_model=args.summary_model or None,
                    interval_sec=args.interval,
                    max_frames=args.max_frames,
                    on_progress=lambda msg: print(msg, flush=True),
                )
                print(res.summary or f"Captioned {len(res.frames)} frames from {res.local_path}")
                return 0
            elif args.media_cmd == "blueprint":
                output_path = args.output
                if output_path is None:
                    work_dir = Path(args.work_dir).expanduser().resolve()
                    output_path = work_dir / "tmp_fb_vid" / "blueprint.md"
                result_path = video_to_blueprint(
                    source=args.source,
                    output_path=output_path,
                    work_dir=args.work_dir,
                    vision_model=args.vision_model,
                    summary_model=args.summary_model,
                    interval_sec=args.interval,
                    max_frames=args.max_frames,
                    on_progress=lambda msg: print(msg, flush=True),
                )
                print(f"Saved blueprint: {result_path}")
                return 0
            else:
                print(f"error: unknown media subcommand: {args.media_cmd}", file=sys.stderr)
                return 1

        if args.command == "agent":
            _ensure_agent_stack(
                port=getattr(args, "port", 8092),
                launch_gui=not getattr(args, "gui", False),
            )
            if getattr(args, "gui", False):
                from .agent import run_agent_gui

                run_agent_gui(
                    initial_prompt=" ".join(args.prompt),
                    model=args.model,
                    port=getattr(args, "port", 8092),
                    no_browser=getattr(args, "no_browser", False),
                )
                return 0
            task = " ".join(args.prompt) or "Check git status and summarize recent changes."
            run_workspace_agent(
                task,
                model=args.model,
                base_url=args.base_url or client.active_base_url,
                api_key=args.api_key,
                show_reasoning=args.show_reasoning,
                allow_edit=args.edit,
                max_steps=args.max_steps,
            )
            return 0
    except ClientError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


def main_qwen4(argv: Optional[List[str]] = None) -> int:
    """Convenience entry point for ``qwen4`` workspace agent."""
    raw = sys.argv[1:] if argv is None else argv
    return main(["agent", "--model", "qwen4", *raw])


def main_qwen4_think(argv: Optional[List[str]] = None) -> int:
    """Convenience entry point for ``qwen4-think`` reasoning workspace agent."""
    raw = sys.argv[1:] if argv is None else argv
    return main(["agent", "--model", "qwen4-think", "--show-reasoning", *raw])


if __name__ == "__main__":
    raise SystemExit(main())
