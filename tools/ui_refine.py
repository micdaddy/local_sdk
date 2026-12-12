"""Automated multi-round Qwen3.5-9B edit -> Playwright screenshot -> Gemma-4 critique loop."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from local_sdk import Client  # noqa: E402
from local_sdk.agent import run_workspace_agent  # noqa: E402
from tools.visual_critique import critique_ui  # noqa: E402


def refine_loop(
    url: str,
    goal: str,
    *,
    workspace: str | Path = ".",
    rounds: int = 2,
    coder_model: str = "qwen3.5-9b",
    critic_model: str = "gemma4",
    viewport: str = "both",
    max_steps: int = 12,
) -> list[dict[str, str]]:
    """Run N rounds of (optional initial build -> visual critique -> coder polish)."""
    client = Client()
    vps = ("desktop", "mobile") if viewport == "both" else (viewport,)
    history: list[dict[str, str]] = []
    if goal.strip():
        print(f"[round 0] Initial build/edit with {coder_model}...")
        run_workspace_agent(
            client,
            goal,
            workspace=workspace,
            model=coder_model,
            allow_edit=True,
            max_steps=max_steps,
        )
    for idx in range(1, rounds + 1):
        print(f"[round {idx}/{rounds}] Capturing screenshots & critiquing with {critic_model}...")
        report = critique_ui(url, model=critic_model, viewports=vps, client=client)
        feedback = "\n\n".join(
            part
            for part in (report.desktop_critique, report.mobile_critique)
            if part.strip()
        )
        history.append(
            {
                "round": str(idx),
                "desktop_path": report.desktop_path,
                "mobile_path": report.mobile_path,
                "feedback": feedback,
            }
        )
        if idx == rounds:
            break
        print(f"[round {idx}/{rounds}] Applying Gemma-4 fixes with {coder_model}...")
        fix_prompt = (
            "Apply the highest-impact CSS/HTML layout, contrast, spacing, and mobile "
            "responsiveness fixes from this visual critique without breaking functionality. "
            "Read only the target UI files directly (avoid broad repo scans):\n\n"
            f"{feedback[:6000]}"
        )
        run_workspace_agent(
            client,
            fix_prompt,
            workspace=workspace,
            model=coder_model,
            allow_edit=True,
            max_steps=max_steps,
        )
    return history


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automated Qwen <-> Gemma visual UI loop.")
    parser.add_argument("url", help="Target URL (e.g. http://127.0.0.1:8090)")
    parser.add_argument("goal", nargs="?", default="", help="Optional initial build/edit goal")
    parser.add_argument("--workspace", default=".", help="Target workspace directory")
    parser.add_argument("--rounds", type=int, default=2, help="Number of critique rounds")
    parser.add_argument("--coder-model", default="qwen3.5-9b", help="Editing model")
    parser.add_argument("--critic-model", default="gemma4", help="Vision critique model")
    parser.add_argument("--viewport", choices=("both", "desktop", "mobile"), default="both")
    parser.add_argument("--max-steps", type=int, default=12, help="Max agent steps per pass")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON summary")
    args = parser.parse_args(argv)

    history = refine_loop(
        args.url,
        args.goal,
        workspace=args.workspace,
        rounds=max(1, args.rounds),
        coder_model=args.coder_model,
        critic_model=args.critic_model,
        viewport=args.viewport,
        max_steps=args.max_steps,
    )
    if args.as_json:
        print(json.dumps(history, indent=2))
    else:
        for item in history:
            print(f"\n=== ROUND {item['round']} CRITIQUE ===\n{item['feedback']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
