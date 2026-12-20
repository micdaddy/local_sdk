# Conventions

## Package layout

- `local_sdk/` is the only importable package. Everything else is tooling or tests.
- `client.py` owns transport. `models.py` owns routing and model metadata.
  Keep them independent: `models.py` must never import from `client.py`.
- New models go in `_REGISTRY` in `models.py`. Do not hardcode model names
  anywhere else; resolve through `get_model()`.

## Dependencies

Runtime dependencies stay empty. The client uses `urllib` from the standard
library. Adding a runtime dependency needs a written justification in the PR.

## Naming

- `snake_case` for functions and variables, `PascalCase` for classes,
  `UPPER_SNAKE_CASE` for module constants.
- Public API is whatever appears in `local_sdk/__init__.py` `__all__`.
  Anything not listed there is internal and may change without notice.

## Errors

- Every error raised by the SDK subclasses `ClientError`.
- Never let a bare `urllib` exception escape. Wrap it at the transport boundary.
- `HTTPError` carries `status` and `body` so callers can branch on the server
  response without re-parsing.

## Typing

- All public functions are annotated. `py.typed` is present; keep it that way.
- Prefer `Optional[X]` over `X | None` to stay compatible with Python 3.9.

## Docstrings

- Every public class and function gets a docstring on the first line stating
  what it does, in the imperative.
- Attribute docstrings on dataclasses go below the field, as string literals.

## Tests

- `pytest`, tests live in `tests/`, named `test_*.py`.
- Transport is faked with `monkeypatch` on `urllib.request.urlopen`. Tests must
  not require a running server.
- Every model in the registry gets at least one routing assertion.

## Style

- `ruff` with `line-length = 100`. Run `ruff check .` before committing.
- No comments that restate the code. Comment the *why*, not the *what*.

## Adding a model

1. Add a `ModelSpec` to `_REGISTRY` with its aliases and defaults.
2. Add a routing assertion in `tests/test_models.py`.
3. Nothing else changes. `Client.chat(model=...)` picks it up automatically.

## Shell & Portrait Agent Conventions
- Always resolve _LOCAL_AI_SDK and _ENGINES\ComfyUI\venv\Scripts\python.exe dynamically across mounted drives rather than hardcoding drive letters.
- Always launch Qwen coding tasks via the PowerShell profile `qwen` function (`WindowTitle='Aider-Agent'`) with `SnapPowerShellAgentTop.ahk` active so it snaps to the portrait monitor.
- Always ensure `Start-Router` is called so both the port 8080 router and the lower-portrait `Engine-Monitor` window run alongside the upper-portrait `Aider-Agent` window.
- Keep PowerShell code blocks compact (<55 lines) and use isual_critique (	ools/visual_critique.py) for Playwright + Gemma-4 UI checks.

### Pre-flight State Verification (Baseline Auditing)

- **Inspect Before Mutating**: Always run read-only state checks (`git status -s`, `git log -n 5 --oneline`, `git diff`, and `Select-String` on target function signatures) before editing code or launching agents so changes never collide with uncommitted work or break existing contracts.
- **Green Baseline First**: Verify `ruff check local_sdk tests` and `pytest -q` pass before and after every edit.
- **No Unverified Assumptions**: Never guess CLI file names, model IDs, or function signaturesâ€”query `/v1/models` and inspect actual source files first.

### Multimodal Model Chaining (VLM-to-LLM)

- **Modality Routing**: Route visual/video keyframes to a Vision-Language Model (`gemma4` with `mmproj`) for structured technical breakdown, then pipe that text output into a reasoning/code LLM (`qwen3.5-9b` / `qwen4`) for architectural synthesis and implementation.
- **Full-Budget Artifact Output**: Use `max_tokens=4096` and persist multi-stage synthesis outputs directly to Markdown files so long breakdowns never truncate in terminal buffers.

## Visual & UI Verification (Human-in-the-Loop)

- Automated checks (`pytest`, `ruff`, `py_compile`) verify syntax and logic only -- never visual quality, color contrast, layout pinning, or line-wrap behavior.
- Any change touching terminal graphics (`eq_spinner.py`, `monitor_art.py`, `nes_cameos.py`, `engine_monitor.py`) or browser UI (`dashboard.html`, `ui.py`) must be rendered live on screen and visually approved by the human operator before `git commit` or `git push`.
- Never put illustrative or "look at this" partial snippets inside fenced code boxes -- keep fenced code blocks strictly for complete, directly executable commands/scripts (use inline backticks for code references in prose).

## Mandatory Visual Inspection Milestone Gate

Every UI, web dashboard, terminal HUD, or sprite/shader change **must** pass visual inspection before committing or pushing:

1. **Web UI (`local_sdk/dashboard.html` & web views):**
   - Run `PYTHONPATH=. python tools/visual_critique.py http://127.0.0.1:8090 --viewport both` (or `vcheck` in PowerShell) to capture desktop (`1440x900`) and mobile (`390x844`) Playwright screenshots and run Gemma 4 vision critique.
   - Persist the full critique artifact to `tmp/visual_inspection_report.md` and resolve any layout, clipping, contrast, or overflow defects prior to commit.
2. **Terminal GUIs (`Aider-Agent` & `Engine-Monitor`):**
   - Reload `Start-Router` and execute a live `qwen` smoke run to visually confirm zero ghost frames, clean viewport clamping, and crisp 32-bit truecolor rendering.

## Mobile App Development Best Practices

- **Stack Role:** `local_sdk` and `Start-Router` (`:8080`) act as the AI orchestration and inference backend; pair them with **Visual Studio Code** as the workbench.
- **Preferred Frameworks:** Favor **React Native (Expo)**, **Flutter**, or **Progressive Web Apps (PWAs)** for fast iteration and single-codebase mobile delivery.
- **VRAM & Compute Preservation:** Avoid running heavy Android emulators alongside local LLMs. Test on a **physical phone** (USB/Wi-Fi QR reload) or a mobile-sized **Brave** viewport to keep GPU VRAM free for inference.
- **PowerShell Inline Python**: Always pipe multi-line Python snippets via stdin (`@' ... '@ | & $py -`) instead of `-c "..."` so PowerShell 5.1 never strips internal triple-quotes.
- **Portrait HUD & Monitor Relaunch**: After any change to `agent.py`, `agent_32.html`, `engine_monitor.py`, `monitor_32.html`, or `$PROFILE`, restart `:8091` + `:8092` and verify both portrait windows tile and switch between party and `BATTLE`.
- **Port- & OS-Agnostic:** Never hardcode ports (`8080`, `8090`, `8091`) or drive letters (`C:\`, `E:\`); always read `LOCAL_SDK_BASE_URL` / `LOCAL_SDK_*_PORT` or bound socket addresses dynamically, and guard Windows-only shell calls (`powershell.exe`) with `os.name == "nt"`.
- **Module-Invoked Tools:** Always run `python -m ruff` and `python -m pytest` instead of bare `ruff` or `pytest` `.exe` shims so Windows Application Control and `-NoProfile` subshells never block execution.

## Architecture & Cross-Platform Ethos
* **Zero-Dependency Python Core:** Keep all inference clients, model routers, agent loops, and tool schemas in pure Python 3.10+ stdlib.
* **Cross-Platform `pwsh` Glue:** Use PowerShell 7+ for bootstrapping, CLI launchers, health checks, and SSH orchestration across Windows, Linux, and macOS.
* **OS-Agnostic Scripting:** Use full cmdlets (`Get-ChildItem`, `Get-Content`, `Invoke-RestMethod`), branch paths via `$IsWindows`/`$IsLinux`/`$IsMacOS`, and emit JSON (`| ConvertTo-Json -Compress`) for LLM tools.
