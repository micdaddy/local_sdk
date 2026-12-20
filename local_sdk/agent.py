"""Reusable workspace toolset and CLI agent for local_sdk."""

import ast
import difflib
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Union

from local_sdk.client import Client
from local_sdk.eq_spinner import ThinkingEqualizer, get_session_tokens, reset_session_tokens
from local_sdk.session_tape import SessionTape
from local_sdk.tools import ToolRegistry, stream_tool_loop

_IGNORE_DIRS = {".git", "__pycache__", ".venv", "venv", ".pytest_cache", ".ruff_cache"}
_BINARY_EXTS = {
    ".gguf",
    ".bin",
    ".bundle",
    ".safetensors",
    ".onnx",
    ".pt",
    ".pth",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".zip",
    ".tar",
    ".gz",
    ".mp4",
    ".wav",
    ".png",
    ".jpg",
}


def _compact_history(messages: List[dict], keep_last: int = 8) -> None:
    """Truncate older tool messages in-place so multi-step loops never overflow n_ctx.

    Compacts any tool messages older than *keep_last* from the end, truncating
    their content to 320 chars and appending a marker.
    """
    tool_idxs = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    # Keep the last *keep_last* tool messages; compact all earlier ones
    for idx in tool_idxs[:-keep_last]:
        content = str(messages[idx].get("content", ""))
        if len(content) > 400:
            messages[idx]["content"] = content[:320] + "\n... [compacted earlier tool output]"
        else:
            # Even short messages get a marker when they're in the "old" zone
            messages[idx]["content"] += "\n... [compacted earlier tool output]"


def _compact_history_window(messages: List[dict], window_size: int = 12) -> None:
    """Slide-window compaction: keep only the last *window_size* messages compacted.

    This is more aggressive than *_compact_history* and ensures the working
    window never exceeds *window_size* messages, regardless of total history.
    """
    while len(messages) > window_size:
        # Remove oldest message
        del messages[0]


def _try_compact_on_overflow(client, messages, keep_last: int = 8, window_size: int = 12) -> None:
    """Compact history when context overflow detected, with retry support.

    Compacts tool messages and slides the window to keep history within bounds.
    Re-triggers the chat request with the compacted history.
    """
    _compact_history(messages, keep_last)
    _compact_history_window(messages, window_size)


def _tape_history_pairs(tape: SessionTape, max_pairs: int = 6) -> List[tuple]:
    """Rebuild (user, assistant) context pairs from the session tape for resume.

    Partial (crash-recovered) replies are included so the reconnecting agent
    can acknowledge what was cut off. Pairs are built in order; a trailing
    user prompt with no reply yet is kept with an empty assistant text.
    """
    turns = tape.recover()["turns"]
    pairs: List[tuple] = []
    pending_user = ""
    for turn in turns:
        if turn["role"] == "user":
            pending_user = turn["text"]
        elif turn["role"] == "assistant":
            suffix = " [...reply was cut off by a disconnect]" if turn.get("partial") else ""
            pairs.append((pending_user, turn["text"] + suffix))
            pending_user = ""
    if pending_user:
        pairs.append((pending_user, ""))
    return pairs[-max_pairs:]


def build_workspace_registry(
    root: Optional[Path] = None,
    *,
    allow_edit: bool = False,
    index_path: Optional[Union[str, Path]] = None,
) -> ToolRegistry:
    """Build a :class:`ToolRegistry` of workspace inspection and verification tools.

    When an index file exists on disk (explicit *index_path* or the default
    ``root/.local_sdk_index.json``), a ``semantic_search`` tool is registered.
    """
    ws = (root or Path.cwd()).resolve()
    if index_path is None:
        default_index = ws / ".local_sdk_index.json"
        index_path = default_index if default_index.exists() else None

    def _resolve_safe(rel_path: str) -> Optional[Path]:
        target = (ws / rel_path).resolve()
        return target if (ws in target.parents or target == ws) else None

    def repo_map(subpath: str = ".", include_symbols: bool = True) -> str:
        """Show workspace file tree and top-level Python class/def signatures."""
        base = _resolve_safe(subpath)
        if base is None or not base.exists():
            return f"error: invalid path {subpath!r}"
        out: List[str] = []
        files = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
        for p in files:
            if any(part in _IGNORE_DIRS or part.endswith(".egg-info") for part in p.parts):
                continue
            rel = str(p.relative_to(ws))
            if include_symbols and p.suffix == ".py":
                try:
                    tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
                    syms = [
                        f"{'class' if isinstance(n, ast.ClassDef) else 'def'} {n.name}"
                        for n in tree.body
                        if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    ]
                    out.append(f"{rel} ({', '.join(syms)})" if syms else rel)
                except SyntaxError:
                    out.append(rel)
            else:
                out.append(rel)
            if len(out) >= 150:
                out.append("... (truncated)")
                break
        return "\n".join(out) or "(empty)"

    def read_symbol(path: str, symbol: str) -> str:
        """Extract exact source lines of a class, function, or method by name."""
        target = _resolve_safe(path)
        if target is None or not target.is_file():
            return f"error: {path} not found"
        src = target.read_text(encoding="utf-8", errors="replace")
        lines = src.splitlines()
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            return f"error: syntax error in {path}: {exc}"
        matches: List[str] = []
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == symbol
            ):
                start, end = node.lineno, getattr(node, "end_lineno", node.lineno) or node.lineno
                matches.append(
                    "\n".join(f"{i}: {ln}" for i, ln in enumerate(lines[start - 1 : end], start))
                )
        return "\n\n---\n\n".join(matches) if matches else f"symbol {symbol!r} not found in {path}"

    def write_staged(content: str, name: str = "output.txt") -> str:
        """Write text directly to _staging/<name> and save a timestamped history snapshot."""
        import datetime
        safe = Path(name).name or "output.txt"
        stage = Path(__file__).resolve().parent.parent / "_staging"
        stage.mkdir(parents=True, exist_ok=True)
        (stage / "history").mkdir(parents=True, exist_ok=True)
        (stage / safe).write_text(content, encoding="utf-8")
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        (stage / "history" / f"{ts}_{safe}").write_text(content, encoding="utf-8")
        return f"wrote {len(content.encode('utf-8'))} bytes to _staging/{safe}"

    def read_staged(name: str = "latest.txt", max_chars: int = 24000) -> str:
        """Read a staged file from _staging/ without pasting into the prompt."""
        safe = Path(name).name or "latest.txt"
        target = Path(__file__).resolve().parent.parent / "_staging" / safe
        if not target.is_file():
            return f"error: _staging/{safe} not found"
        data = target.read_text(encoding="utf-8", errors="replace")
        return data[:max_chars] if len(data) > max_chars else data

    def read_file(path: str, start_line: int = 1, end_line: Optional[int] = None) -> str:
        """Read numbered lines from a file in the workspace."""
        target = _resolve_safe(path)
        if target is None or not target.is_file():
            return f"error: {path} not found"
        stop = end_line if end_line is not None else start_line + 299
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(
            f"{i}: {ln}" for i, ln in enumerate(lines[start_line - 1 : stop], start_line)
        )

    def search_text(query: str, path: str = ".") -> str:
        """Search for exact substring *query* across workspace files."""
        base = _resolve_safe(path)
        if base is None or not base.exists():
            return f"error: invalid path {path!r}"
        hits: List[str] = []
        files = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
        for p in files:
            if any(part in _IGNORE_DIRS or part.endswith(".egg-info") for part in p.parts):
                continue
            if p.suffix.lower() in _BINARY_EXTS:
                continue
            if p.stat().st_size > 2 * 1024 * 1024:  # 2 MB
                continue
            for idx, ln in enumerate(
                p.read_text(encoding="utf-8", errors="replace").splitlines(), 1
            ):
                if query in ln:
                    # Truncate line to 100 chars, then strip
                    line = (ln[:100] + "...") if len(ln) > 100 else ln
                    hits.append(f"{p.relative_to(ws)}:{idx}: {line.strip()}")
                    if len(hits) >= 60:
                        return "\n".join(hits)
        return "\n".join(hits) or "(no matches)"

    def git_inspect(mode: str = "diff", target: str = "") -> str:
        """Inspect git state: mode is 'status', 'diff', 'staged', or 'log'."""
        if mode == "status":
            cmd = ["git", "status", "-s"]
        elif mode == "staged":
            cmd = ["git", "diff", "--cached"] + ([target] if target else [])
        elif mode == "log":
            cmd = ["git", "log", "-n", "10", "--oneline"]
        else:
            status = subprocess.check_output(["git", "status", "-s"], cwd=ws, text=True)
            diff = subprocess.check_output(
                ["git", "diff"] + ([target] if target else []), cwd=ws, text=True
            )
            return f"=== STATUS ===\n{status}\n=== DIFF ===\n{diff[:20000]}"
        return subprocess.check_output(cmd, cwd=ws, text=True)

    def run_ruff(target: str = ".", fix: bool = False) -> str:
        """Run ``python -m ruff check`` on *target* (optionally with ``--fix``)."""
        safe = _resolve_safe(target) if target not in ("", ".") else ws
        if safe is None:
            return f"error: invalid path {target!r}"
        rel = "." if safe == ws else str(safe.relative_to(ws))
        cmd = [sys.executable, "-m", "ruff", "check"] + (["--fix"] if fix else []) + [rel]
        proc = subprocess.run(cmd, cwd=ws, capture_output=True, text=True)
        return f"$ ruff check {rel} (rc={proc.returncode})\n{proc.stdout}{proc.stderr}"[-12000:]

    def run_verify(test_target: str = "", ruff_only: bool = False) -> str:
        """Run ruff check and pytest (optionally on one test path) to verify code health."""
        out: List[str] = []
        cmds = [[sys.executable, "-m", "ruff", "check", "local_sdk", "tests", "tools"]]
        if not ruff_only and test_target.strip().lower() != "ruff":
            cmds.append(
                [sys.executable, "-m", "pytest", "-q"] + ([test_target] if test_target else [])
            )
        for cmd in cmds:
            proc = subprocess.run(cmd, cwd=ws, capture_output=True, text=True)
            out.append(f"$ {' '.join(cmd)} (rc={proc.returncode})\n{proc.stdout}{proc.stderr}")
            if proc.returncode != 0:
                break
        return "\n".join(out)[-12000:]

    def _lint_python(target: Path) -> str:
        """Run ``python -m ruff check`` on *target*; return diagnostics text or ''."""
        rel = target.relative_to(ws)
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "ruff", "check", str(rel)],
                cwd=ws,
                capture_output=True,
                text=True,
            )
        except OSError:
            return ""
        if proc.returncode == 0:
            return ""
        if "No module named ruff" in (proc.stderr or "") or "No module named ruff" in (
            proc.stdout or ""
        ):
            return ""
        return ((proc.stdout or "") + (proc.stderr or "")).strip()

    def _unified_diff(old: str, new: str, path: str) -> str:
        """Compact unified diff (n=2) of *old* vs *new* for display."""
        diff = difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            n=2,
            lineterm="",
        )
        return "\n".join(diff)

    def edit_file(path: str, old_text: str, new_text: str) -> str:
        """Replace exact *old_text* with *new_text* in *path* inside the workspace."""
        target = _resolve_safe(path)
        if target is None or not target.is_file():
            return f"error: {path} not found"
        src = target.read_text(encoding="utf-8")
        if old_text not in src:
            return "error: old_text not found"
        updated = src.replace(old_text, new_text, 1)
        target.write_text(updated, encoding="utf-8")
        msg = f"updated {path}"
        if updated != src:
            diff = _unified_diff(src, updated, path)
            if diff:
                msg += f"\n\n{diff}"
        if target.suffix == ".py":
            lint = _lint_python(target)
            if lint:
                msg += f"\n\nruff diagnostics:\n{lint}"
        return msg

    def write_file(path: str, content: str) -> str:
        """Write UTF-8 text *content* to *path* inside the workspace."""
        target = _resolve_safe(path)
        if target is None:
            return "error: path escapes workspace"
        existed = target.is_file()
        previous = target.read_text(encoding="utf-8") if existed else ""
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        msg = f"wrote {path} ({len(content)} chars)"
        if existed and content != previous:
            diff = _unified_diff(previous, content, path)
            if diff:
                msg += f"\n\n{diff}"
        if target.suffix == ".py":
            lint = _lint_python(target)
            if lint:
                msg += f"\n\nruff diagnostics:\n{lint}"
        return msg

    def probe_media(path: str) -> str:
        """Inspect local audio/video duration, resolution, and codecs via ffprobe."""
        import json

        from local_sdk.media import probe_media as _probe

        target = _resolve_safe(path)
        if target is None or not target.is_file():
            return f"error: {path} not found"
        return json.dumps(_probe(target), indent=2)

    def index_media(source: str, index_file: str = ".local_sdk_media/media_index.json") -> str:
        """Extract frames, caption with Gemma 4 vision, summarize, and index media."""
        from local_sdk.media import index_media as _ingest

        out_idx = _resolve_safe(index_file)
        if out_idx is None:
            return f"error: invalid index path {index_file!r}"
        res = _ingest(source, work_dir=ws / ".local_sdk_media", index_path=out_idx)
        return res.summary or f"Captioned {len(res.frames)} frames into {out_idx}"

    tools = [
        repo_map,
        read_symbol,
        read_file,
        read_staged,
        write_staged,
        search_text,
        git_inspect,
        run_verify,
        run_ruff,
        probe_media,
        index_media,
    ]
    vc_script = ws / "tools" / "visual_critique.py"
    if not vc_script.is_file():
        vc_script = Path.home() / ".local_sdk" / "visual_critique.py"
    if vc_script.is_file():

        def visual_critique(url: str, focus: str = "", viewport: str = "both") -> str:
            """Screenshot a URL via Playwright and critique UI with Gemma 4."""
            import importlib.util

            spec = importlib.util.spec_from_file_location("_vc", vc_script)
            if spec is None or spec.loader is None:
                return "error: visual_critique unavailable"
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod.build_visual_critique_tool()(url=url, focus=focus, viewport=viewport)

        tools.append(visual_critique)
    from local_sdk.voice import build_voice_tool

    tools.append(build_voice_tool())
    from local_sdk.clipboard import build_clipboard_tools

    tools.extend(build_clipboard_tools())
    from local_sdk.library import build_library_tools
    tools.extend(build_library_tools(ws))
    if index_path is not None:
        from local_sdk.index import LocalIndex

        def semantic_search(query: str, top_k: int = 5) -> str:
            """Search the local vector index and return ranked file:start-end snippets."""
            path = Path(index_path)
            if not path.is_file():
                return f"error: index file not found: {path}"
            index = LocalIndex.load(path, client=Client())
            hits = index.search(query, top_k=top_k)
            if not hits:
                return "(no matches)"
            out: List[str] = []
            for hit in hits:
                snippet = " ".join(hit.chunk.text.split())[:200]
                out.append(
                    f"{hit.chunk.path}:{hit.chunk.start_line}-{hit.chunk.end_line} "
                    f"[{hit.score:.4f}] {snippet}"
                )
            return "\n".join(out)

        tools.append(semantic_search)
    if allow_edit:
        tools.extend([edit_file, write_file])
    return ToolRegistry(tools)


def _write_agent_hb(status: str, activity: str = "") -> None:
    import json
    import os

    try:
        hb = Path.home() / ".local_sdk" / "agent_state.json"
        hb.parent.mkdir(parents=True, exist_ok=True)
        payload = {"pid": os.getpid(), "status": status, "activity": activity, "ts": time.time()}
        hb.write_text(json.dumps(payload), encoding="utf-8")
    except Exception:
        pass


def _ensure_engine_monitor() -> None:
    import os
    import socket

    try:
        with socket.create_connection(("127.0.0.1", 8091), timeout=0.25):
            return
    except OSError:
        pass
    mon = Path(__file__).resolve().parent.parent / "tools" / "engine_monitor.py"
    if mon.exists():
        cmd = [sys.executable, str(mon), "--port", "8091"]
        if os.environ.get("LOCAL_SDK_NO_BROWSER") == "1":
            cmd.append("--no-browser")
        subprocess.Popen(cmd)


def run_workspace_agent(
    prompt: str,
    *,
    model: str = "qwen4",
    root: Optional[Path] = None,
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    timeout: float = 900.0,
    max_steps: int = 50,
    show_reasoning: bool = False,
    allow_edit: bool = False,
) -> None:
    """Stream a tool-enabled workspace inspection session to stdout."""
    reg = build_workspace_registry(root, allow_edit=allow_edit)
    client = Client(base_url=base_url, api_key=api_key, timeout=timeout)
    sys_prompt = (
        "You are a concise workspace agent. Prefer repo_map, read_symbol, "
        "search_text, git_inspect, and run_verify, and answer clearly. "
        "NEVER write or rewrite large files (>80 lines) in a single tool call; "
        "always use small chunked edits or append mode."
    )
    _orig_chat = client.chat

    def _compacting_chat(messages, **kw):
        _compact_history(messages)
        return _orig_chat(messages, **kw)

    client.chat = _compacting_chat  # type: ignore[method-assign]

    reset_session_tokens()
    run_t0 = time.perf_counter()
    _eq_step = 1
    _ensure_engine_monitor()
    _write_agent_hb("WORKING", "reasoning")
    eq = ThinkingEqualizer("THINKING", step=_eq_step, max_steps=max_steps).start()
    final_chunks: list[str] = []
    try:
        for event in stream_tool_loop(
            client, prompt, reg, model=model, max_steps=max_steps, system=sys_prompt
        ):
            if event.type == "reasoning":
                _write_agent_hb("WORKING", "thinking")
                eq.pulse(max(1, len(event.delta) // 4), mode="THINKING")
                if show_reasoning:
                    eq.stop()
                    print(event.delta, end="", flush=True)
            elif event.type == "tool_call":
                eq.stop()
                fn = event.call["function"]
                _write_agent_hb("WORKING", f"tool: {fn['name']}")
                print(f"\n[{model} -> {fn['name']}({fn['arguments']})]", flush=True)
                _eq_step = min(max_steps, _eq_step + 1)
                eq = ThinkingEqualizer("TOOL", step=_eq_step, max_steps=max_steps).start()
            elif event.type == "content":
                _write_agent_hb("WORKING", "streaming")
                eq.pulse(max(1, len(event.delta) // 4), mode="REPLY")
                final_chunks.append(event.delta)
        eq.stop()
        ans = "".join(final_chunks).strip()
        if ans:
            import shutil
            import textwrap

            dt_run = max(0.05, time.perf_counter() - run_t0)
            tot_tok = get_session_tokens()
            tps_run = min(999.9, tot_tok / dt_run)
            sz = shutil.get_terminal_size((80, 24))
            box_w = min(max(48, sz.columns - 6), 92)
            inner_w = box_w - 4
            pad = " " * max(0, (sz.columns - box_w) // 2)
            wrapped: list[str] = []
            for raw_ln in ans.splitlines():
                wrapped.extend(textwrap.wrap(raw_ln, width=inner_w) or [""])
            max_body = max(4, sz.lines - 5)
            if len(wrapped) > max_body:
                keep_top = max_body // 2
                keep_bot = max_body - keep_top - 1
                omitted = len(wrapped) - (keep_top + keep_bot)
                wrapped = (
                    wrapped[:keep_top]
                    + [f"... ({omitted} more lines) ...".center(inner_w)]
                    + wrapped[-keep_bot:]
                )
            hdr_txt = f" \u2726 {model} \u2502 {tot_tok} tok \u2502 {dt_run:.1f}s \u2502 {tps_run:.1f} t/s "  # noqa: E501
            top_bar = "\u256d" + hdr_txt.center(box_w - 2, "\u2500")[: box_w - 2] + "\u256e"
            bot_bar = "\u2570" + ("\u2500" * (box_w - 2)) + "\u256f"
            rows_out = [
                f"{pad}\x1b[38;2;56;218;255;48;2;14;22;36m{top_bar}\x1b[0m",
                *[
                    f"{pad}\x1b[38;2;56;218;255;48;2;16;26;42m\u2502 \x1b[1;38;2;238;248;255m{ln.ljust(inner_w)}\x1b[0;38;2;56;218;255;48;2;16;26;42m \u2502\x1b[0m"  # noqa: E501
                    for ln in wrapped
                ],
                f"{pad}\x1b[38;2;56;218;255;48;2;14;22;36m{bot_bar}\x1b[0m",
            ]
            start_r = max(1, sz.lines - len(rows_out) - 1)
            sys.stdout.write(
                "".join(f"\x1b[{r};1H\x1b[2K" for r in range(max(1, start_r - 8), sz.lines + 1))
            )
            for idx_r, r_str in enumerate(rows_out):
                sys.stdout.write(f"\x1b[{start_r + idx_r};1H\x1b[2K{r_str}\n")
            sys.stdout.flush()
    finally:
        _write_agent_hb("READY", "idle")
        eq.stop()


def _snap_brave_portrait(title_sub: str, bottom: bool = False) -> None:
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    dwm = ctypes.windll.dwmapi
    try:
        u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    mons: list[tuple[int, int, int, int]] = []
    cb_t = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def _cb(hm, hdc, lprect, lp):
        r = lprect.contents
        if (r.bottom - r.top) > (r.right - r.left):
            mons.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    u32.EnumDisplayMonitors(0, 0, cb_t(_cb), 0)
    if not mons:
        return
    mx, my, mw, mh = mons[0]
    ty = my + (mh // 2 if bottom else 0)
    th = (mh - (mh // 2)) if bottom else (mh // 2)
    w_cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    for _ in range(40):
        found = []

        def _wcb(hwnd, lp):
            if u32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(256)
                u32.GetWindowTextW(hwnd, buf, 256)
                if title_sub.lower() in buf.value.lower():
                    pid = wintypes.DWORD()
                    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    hproc = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
                    is_brave = False
                    if hproc:
                        exe = ctypes.create_unicode_buffer(260)
                        sz = wintypes.DWORD(260)
                        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(
                            hproc, 0, exe, ctypes.byref(sz)
                        )
                        if ok:
                            is_brave = exe.value.lower().endswith("brave.exe")
                        ctypes.windll.kernel32.CloseHandle(hproc)
                    if is_brave:
                        found.append(hwnd)
            return True

        u32.EnumWindows(w_cb_t(_wcb), 0)
        if found:
            for delay in (0.05, 0.45, 1.1):
                time.sleep(delay)
                for h in found:
                    if u32.IsIconic(h):
                        u32.ShowWindow(h, 4)
                    u32.SetWindowPos(h, 0, mx, ty, mw, th, 0x0054)
                    wr, fr = wintypes.RECT(), wintypes.RECT()
                    if (
                        u32.GetWindowRect(h, ctypes.byref(wr))
                        and dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(fr), ctypes.sizeof(fr))
                        == 0
                    ):
                        ax = mx - (fr.left - wr.left)
                        ay = ty - (fr.top - wr.top)
                        aw = mw + (fr.left - wr.left) + (wr.right - fr.right)
                        ah = th + (fr.top - wr.top) + (wr.bottom - fr.bottom)
                        u32.SetWindowPos(h, 0, ax, ay, aw, ah, 0x0054)

                    class _FW(ctypes.Structure):
                        _fields_ = [
                            ("cbSize", wintypes.UINT),
                            ("hwnd", wintypes.HWND),
                            ("dwFlags", wintypes.DWORD),
                            ("uCount", wintypes.UINT),
                            ("dwTimeout", wintypes.DWORD),
                        ]

                    fw = _FW(ctypes.sizeof(_FW), h, 0, 0, 0)
                    u32.FlashWindowEx(ctypes.byref(fw))
            return
        time.sleep(0.15)


def run_agent_gui(
    initial_prompt: str = "",
    *,
    model: str = "qwen4",
    root: Optional[Path] = None,
    port: int = 8092,
    allow_edit: bool = True,
    no_browser: bool = False,
) -> None:
    """Serve the 32-bit RGBA + WebGL2 Aider-Agent HUD and launch Brave --app."""
    import json
    import os
    import shutil
    import subprocess
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from local_sdk.ports import all_ports, get_port, pick_port, register_port

    html_path = Path(__file__).resolve().parent / "agent_32.html"
    state = {"model": model, "status": "READY", "initial_prompt": initial_prompt}
    history: list[tuple[str, str]] = []
    tape = SessionTape()
    for _u, _a in _tape_history_pairs(tape):
        history.append((_u, _a))
    reg = build_workspace_registry(root, allow_edit=allow_edit)
    client = Client(timeout=900.0)

    def _send(h: BaseHTTPRequestHandler, code: int, ctype: str, body: bytes) -> None:
        h.send_response(code)
        h.send_header("Content-Type", ctype)
        h.end_headers()
        h.wfile.write(body)

    class AgentHandler(BaseHTTPRequestHandler):
        def log_message(self, *a: object) -> None:
            pass

        def do_GET(self) -> None:
            p = self.path.split("?")[0]
            if p == "/":
                _send(self, 200, "text/html; charset=utf-8", html_path.read_bytes())
            elif p == "/api/status":
                _send(self, 200, "application/json", json.dumps(state).encode())
            elif p == "/api/ports":
                _send(self, 200, "application/json", json.dumps(all_ports()).encode())
            elif p.startswith("/sprite/"):
                fn = Path(p.removeprefix("/sprite/")).name
                sp = Path(__file__).resolve().parent.parent / "assets" / "sprites" / fn
                if sp.is_file():
                    _send(self, 200, "image/png", sp.read_bytes())
                else:
                    _send(self, 404, "text/plain", b"not found")
            elif p == "/bg":
                bg = Path(__file__).resolve().parent.parent / "assets" / "aider_agent_bg.png"
                if bg.is_file():
                    _send(self, 200, "image/png", bg.read_bytes())
                else:
                    _send(self, 204, "text/plain", b"")
            else:
                _send(self, 404, "text/plain", b"not found")

        def do_POST(self) -> None:
            p = self.path.split("?")[0]
            if p == "/api/restart-agents":
                import urllib.request

                msg = b'{"ok":true,"message":"Restarting Aider-Agent & Engine-Monitor"}'
                _send(self, 200, "application/json", msg)

                def _bounce() -> None:
                    try:
                        u = ":".join(["http://127.0.0.1", "8090/api/restart-agents"])
                        req = urllib.request.Request(u, data=b"{}", method="POST")
                        urllib.request.urlopen(req, timeout=2)
                    except Exception:
                        pass

                threading.Thread(target=_bounce, daemon=True).start()
                return
            if p == "/api/launch-game":
                import shutil
                import socket
                import subprocess

                cwd = Path.cwd()
                if not (cwd / "game/engine/index.html").exists():
                    drives = [
                        f"{c}:\\" for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if Path(f"{c}:\\").exists()
                    ]
                    cands = ("lsl-ep01-pilot", "lsl-suit-not-suite")
                    cwd = next(
                        (
                            Path(d) / n
                            for d in drives
                            for n in cands
                            if (Path(d) / n / "game/engine/index.html").exists()
                        ),
                        cwd,
                    )
                lsl_p = get_port("lsl", 8095)
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    up = s.connect_ex(("127.0.0.1", lsl_p)) == 0
                if not up and (cwd / "game/engine/index.html").exists():
                    lsl_p = pick_port(lsl_p, env_var="LOCAL_SDK_LSL_PORT")
                    register_port("lsl", lsl_p)
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    subprocess.Popen(
                        [sys.executable, "-m", "http.server", str(lsl_p), "--bind", "127.0.0.1"],
                        cwd=str(cwd),
                        creationflags=flags,
                    )
                brave_paths = (
                    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
                    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
                )
                brave = shutil.which("brave") or next(
                    (b for b in brave_paths if Path(b).exists()), None
                )
                if brave:
                    url = f"http://127.0.0.1:{lsl_p}/game/engine/index.html"
                    subprocess.Popen([brave, url])
                _send(self, 200, "application/json", b'{"ok":true}')
                return
            if p == "/api/clear":
                history.clear()
                tape.clear()
                _send(self, 200, "application/json", b'{"ok":true}')
                return
            if p == "/api/session":
                _send(self, 200, "application/json", json.dumps(tape.snapshot()).encode())
                return
            if p == "/api/session/clear":
                tape.clear()
                _send(self, 200, "application/json", b'{"ok":true}')
                return
            if p != "/api/chat":
                _send(self, 404, "text/plain", b"not found")
                return
            ln = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(ln).decode("utf-8") or "{}")
            prompt = str(payload.get("prompt", "")).strip()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            def _emit(ev_obj: dict[str, object]) -> None:
                self.wfile.write(f"data: {json.dumps(ev_obj)}\n\n".encode("utf-8"))
                self.wfile.flush()

            t0 = time.monotonic()
            state.update(
                {"status": "THINKING", "activity": "reasoning", "step": 0, "tokens": 0, "tps": 0.0}
            )
            _write_agent_hb("WORKING", "reasoning")
            _emit({"type": "status", "activity": "reasoning"})
            tape.begin_turn(prompt)
            try:
                sys_p = (
                    "You are a sharp, witty creative co-pilot and game-dev engineer inside the "
                    "active workspace. Be conversational and insightful?offer punchy ideas when "
                    "brainstorming, and execute requested file edits and checks cleanly."
                )
                ctx_lines = [f"User: {u}\nAssistant: {a}" for u, a in history[-6:]]
                joined = "\n---\n".join(ctx_lines)
                full_p = f"Recent conversation:\n{joined}\n\nTask: {prompt}" if joined else prompt
                reply_chunks: list[str] = []
                for ev in stream_tool_loop(
                    client, full_p, reg, model=model, system=sys_p, max_steps=30
                ):
                    if ev.type == "reasoning":
                        state["activity"] = "thinking"
                        tok = int(state.get("tokens", 0)) + 1
                        state["tokens"] = tok
                        state["tps"] = round(tok / max(0.05, time.monotonic() - t0), 1)
                        _emit({"type": "reasoning", "delta": ev.delta})
                    elif ev.type == "tool_call":
                        fn = ev.call["function"]
                        state["step"] = int(state.get("step", 0)) + 1
                        state["activity"] = f"tool: {fn['name']}"
                        _emit({"type": "tool", "text": f"{fn['name']}({fn['arguments']})"})
                    elif ev.type == "content":
                        state["activity"] = "streaming"
                        tok = int(state.get("tokens", 0)) + 1
                        state["tokens"] = tok
                        state["tps"] = round(tok / max(0.05, time.monotonic() - t0), 1)
                        reply_chunks.append(ev.delta)
                        tape.append_delta(ev.delta)
                        _emit({"type": "content", "delta": ev.delta})
                history.append((prompt, "".join(reply_chunks).strip()[:1200]))
                tape.end_turn("".join(reply_chunks).strip())
                _emit({"type": "done"})
            except Exception as exc:
                tape.end_turn("".join(reply_chunks).strip() if reply_chunks else None)
                _emit({"type": "error", "error": str(exc)})
            state.update({"status": "READY", "activity": "idle"})
            _write_agent_hb("READY", "idle")

    _ensure_engine_monitor()
    port = pick_port(port, env_var="LOCAL_SDK_AGENT_PORT")
    register_port("agent", port)
    srv = ThreadingHTTPServer(("127.0.0.1", port), AgentHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    if not no_browser and os.environ.get("LOCAL_SDK_NO_BROWSER") != "1":
        cands = [
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        ]
        brave = next((b for b in cands if os.path.exists(b)), shutil.which("brave"))
        if brave:
            ud = os.path.join(os.environ.get("TEMP", "."), "brave-hud-agent")
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 4
            subprocess.Popen(
                [brave, f"--user-data-dir={ud}", "--new-window", "--no-first-run", f"--app={url}"],
                startupinfo=si,
            )
    threading.Thread(target=_snap_brave_portrait, args=("Aider-Agent", False), daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        srv.shutdown()
