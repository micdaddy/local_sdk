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
- **No Unverified Assumptions**: Never guess CLI file names, model IDs, or function signatures—query `/v1/models` and inspect actual source files first.

### Multimodal Model Chaining (VLM-to-LLM)

- **Modality Routing**: Route visual/video keyframes to a Vision-Language Model (`gemma4` with `mmproj`) for structured technical breakdown, then pipe that text output into a reasoning/code LLM (`qwen3.5-9b` / `qwen4`) for architectural synthesis and implementation.
- **Full-Budget Artifact Output**: Use `max_tokens=4096` and persist multi-stage synthesis outputs directly to Markdown files so long breakdowns never truncate in terminal buffers.
