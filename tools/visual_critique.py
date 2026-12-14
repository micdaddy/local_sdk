"""Playwright screenshot + Gemma-4 vision critique loop connecting local_sdk with webdev."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import string
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from local_sdk import Client, ModelSpec, register_model

DEFAULT_CRITIQUE_PROMPT = (
    "Critique this web UI screenshot for layout alignment, visual hierarchy, contrast, "
    "spacing, responsive overflow, and polish. List concrete CSS/HTML fixes."
)


@dataclass
class ScreenshotResult:
    engine: str
    desktop: str
    mobile: str


@dataclass
class VisualCritiqueResult:
    url: str
    model: str
    desktop_path: str
    mobile_path: str
    desktop_critique: str = ""
    mobile_critique: str = ""


def find_webdev_root(explicit: str | Path | None = None) -> Path:
    """Locate the portable webdev bundle across drives or via WEBDEV_ROOT."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_root = os.environ.get("WEBDEV_ROOT")
    if env_root:
        candidates.append(Path(env_root))
    rel = Path("_MODELS") / "llm" / "qwen4-35b-a3b-bf16-portable"
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            if drive.exists():
                candidates.append(drive / rel)
    else:
        candidates.extend([Path.home() / rel, Path("/opt") / rel])
    for cand in candidates:
        if (cand / "webdev" / "screenshot.mjs").is_file():
            return cand
    raise FileNotFoundError("Could not locate webdev/screenshot.mjs across available drives.")


def resolve_node_env(webdev_root: Path) -> tuple[str, dict[str, str]]:
    """Return (node_executable, env) wired to the portable Playwright bundle."""
    env = os.environ.copy()
    tools_dir = webdev_root / "bin" / "webdev-tools"
    browsers_dir = webdev_root / "bin" / "ms-playwright"
    if browsers_dir.exists():
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)
    node_bin: str | None = None
    if tools_dir.is_dir():
        for child in sorted(tools_dir.iterdir()):
            if child.is_dir() and child.name.startswith("node-v"):
                exe = child / ("node.exe" if os.name == "nt" else "bin/node")
                if exe.is_file():
                    node_bin = str(exe)
                    env["PATH"] = f"{child}{os.pathsep}{env.get('PATH', '')}"
                    break
    if not node_bin:
        node_bin = shutil.which("node")
    if not node_bin:
        raise FileNotFoundError("Node.js runtime not found in portable webdev-tools or PATH.")
    if not env.get("BRAVE_PATH"):
        for _cand in (
            webdev_root / "bin" / "webdev-tools" / "brave" / "brave.exe",
            Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"),
            Path(r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe"),
        ):
            if _cand.is_file():
                env["BRAVE_PATH"] = str(_cand)
                break
    return node_bin, env


MOBILE_DEVICES: dict[str, tuple[int, int]] = {
    "iphone-14": (390, 844),
    "pixel-8": (412, 915),
    "ipad-mini": (744, 1133),
}


def capture_screenshots(
    url: str,
    out_prefix: str | Path | None = None,
    *,
    webdev_root: str | Path | None = None,
    use_brave: bool = False,
    device: str = "iphone-14",
    timeout: int = 45,
) -> ScreenshotResult:
    """Capture desktop (1440x900) and mobile (390x844) PNGs via Playwright."""
    root = find_webdev_root(webdev_root)
    script = root / "webdev" / "screenshot.mjs"
    node_bin, env = resolve_node_env(root)
    if out_prefix is None:
        tmp_dir = Path(tempfile.mkdtemp(prefix="visual_critique_"))
        prefix = tmp_dir / "shot"
    else:
        prefix = Path(out_prefix)
        prefix.parent.mkdir(parents=True, exist_ok=True)
    cmd = [node_bin, str(script), url, str(prefix)]
    if device:
        cmd.extend(["--device", device])
    if use_brave or env.get("BRAVE_PATH"):
        cmd.append("--brave")
    proc = subprocess.run(
        cmd,
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    payload = json.loads(lines[-1])
    return ScreenshotResult(
        engine=str(payload.get("engine", "chromium")),
        desktop=str(payload["desktop"]),
        mobile=str(payload["mobile"]),
    )


def resolve_vision_model(client: Any, requested: str = "gemma4") -> str:
    """Resolve short aliases like gemma4 to a live server Gemma-4 vision model ID."""
    if requested.lower() not in {"gemma4", "gemma-4", "auto", "vision"}:
        return requested
    try:
        models = client.list_models()
    except Exception:
        return requested
    ids = [m["id"] if isinstance(m, dict) else str(m) for m in models]
    gemma = [m for m in ids if "gemma-4" in m.lower() and not m.lower().endswith("-think")]
    if not gemma:
        return requested
    found = gemma[0]
    register_model(ModelSpec(name=found, tags=("chat", "vision", "fast")))
    return found


def critique_ui(
    url: str,
    *,
    prompt: str = DEFAULT_CRITIQUE_PROMPT,
    model: str = "gemma4",
    viewports: Sequence[str] = ("desktop", "mobile"),
    out_prefix: str | Path | None = None,
    webdev_root: str | Path | None = None,
    use_brave: bool = False,
    device: str = "iphone-14",
    client: Any = None,
) -> VisualCritiqueResult:
    """Screenshot a URL and run Gemma-4 vision critique over requested viewports."""
    shots = capture_screenshots(
        url, out_prefix=out_prefix, webdev_root=webdev_root, use_brave=use_brave, device=device
    )
    sdk_client = client if client is not None else Client()
    active_model = resolve_vision_model(sdk_client, model)
    desktop_notes = ""
    mobile_notes = ""
    if "desktop" in viewports:
        res = sdk_client.vision(f"[Desktop 1440x900] {prompt}", shots.desktop, model=active_model)
        desktop_notes = res.content
    if "mobile" in viewports:
        w, h = MOBILE_DEVICES.get(device, (390, 844))
        res = sdk_client.vision(
            f"[Mobile {device} {w}x{h} touch] {prompt}", shots.mobile, model=active_model
        )
        mobile_notes = res.content
    return VisualCritiqueResult(
        url=url,
        model=active_model,
        desktop_path=shots.desktop,
        mobile_path=shots.mobile,
        desktop_critique=desktop_notes,
        mobile_critique=mobile_notes,
    )


def build_visual_critique_tool(
    client: Any = None,
    *,
    model: str = "gemma4",
    webdev_root: str | Path | None = None,
) -> Callable[..., str]:
    """Return a workspace-compatible callable for ToolRegistry registration."""

    def visual_critique(
        url: str,
        focus: str = "",
        viewport: str = "both",
        device: str = "iphone-14",
    ) -> str:
        """Capture desktop/mobile Playwright screenshots of a URL and critique UI with Gemma 4.

        :param url: HTTP URL to inspect (for example http://127.0.0.1:8090)
        :param focus: Optional specific design or layout check to emphasize
        :param viewport: One of desktop, mobile, or both
        :returns: JSON report with screenshot paths and Gemma 4 visual critique
        """
        prompt = f"{DEFAULT_CRITIQUE_PROMPT} Focus: {focus}" if focus else DEFAULT_CRITIQUE_PROMPT
        vps = ("desktop", "mobile") if viewport == "both" else (viewport,)
        report = critique_ui(
            url,
            prompt=prompt,
            model=model,
            viewports=vps,
            webdev_root=webdev_root,
            device=device,
            client=client,
        )
        return json.dumps(asdict(report), indent=2)

    return visual_critique


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Playwright + Gemma-4 visual UI critique.")
    parser.add_argument("url", help="Target URL (e.g. http://127.0.0.1:8090)")
    parser.add_argument("--prompt", default=DEFAULT_CRITIQUE_PROMPT, help="Critique prompt")
    parser.add_argument("--model", default="gemma4", help="Vision model alias/name")
    parser.add_argument("--viewport", choices=("both", "desktop", "mobile"), default="both")
    parser.add_argument("--device", choices=tuple(MOBILE_DEVICES), default="iphone-14")
    parser.add_argument("--out-prefix", default=None, help="Output PNG path prefix")
    parser.add_argument("--brave", action="store_true", help="Use Brave via BRAVE_PATH")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)
    if getattr(args, "out_prefix", None):
        args.out_prefix = str(Path(args.out_prefix).resolve())

    vps = ("desktop", "mobile") if args.viewport == "both" else (args.viewport,)
    report = critique_ui(
        args.url,
        prompt=args.prompt,
        model=args.model,
        viewports=vps,
        out_prefix=args.out_prefix,
        use_brave=args.brave,
        device=args.device,
    )
    if args.as_json:
        print(json.dumps(asdict(report), indent=2))
    else:
        if report.desktop_critique:
            print(f"=== DESKTOP ({report.desktop_path}) ===\n{report.desktop_critique}\n")
        if report.mobile_critique:
            print(f"=== MOBILE ({report.mobile_path}) ===\n{report.mobile_critique}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
