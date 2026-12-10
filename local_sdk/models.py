"""Model registry and routing rules.

Every model the local server exposes is described here. Adding a model is a
matter of adding one :class:`ModelSpec` to ``_REGISTRY``.
"""

import json
import os
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union


class UnknownModel(ValueError):
    """Raised when a model name is not in the registry."""


@dataclass(frozen=True)
class ModelSpec:
    """Static description of a routable model."""

    name: str
    """Name sent to the server in the ``model`` field."""

    aliases: tuple = ()
    """Alternative names that resolve to this model."""

    reasoning: bool = False
    """Whether the model emits thinking tokens before the answer."""

    default_max_tokens: Optional[int] = None
    """Applied when the caller does not pass ``max_tokens``."""

    default_temperature: Optional[float] = None
    """Applied when the caller does not pass ``temperature``."""

    tags: tuple = ()
    """Free-form labels used by :func:`route`."""

    supports_tools: bool = True
    """Whether the model supports OpenAI-style function/tool calling."""

    def matches(self, name: str) -> bool:
        """Return True if *name* resolves to this model."""
        return name == self.name or name in self.aliases


_REGISTRY: Dict[str, ModelSpec] = {
    spec.name: spec
    for spec in (
        ModelSpec(
            name="qwen4",
            aliases=("qwen-4",),
            default_max_tokens=4096,
            default_temperature=0.7,
            tags=("chat", "general"),
        ),
        ModelSpec(
            name="qwen4-think",
            aliases=("qwen-4-think", "qwen4-thinking"),
            reasoning=True,
            default_max_tokens=8192,
            default_temperature=0.6,
            tags=("chat", "reasoning"),
        ),
        ModelSpec(
            name="gemma4",
            aliases=("gemma-4",),
            default_max_tokens=4096,
            default_temperature=0.7,
            tags=("chat", "general", "fast", "vision"),
        ),
        ModelSpec(
            name="qwen3.5-9b",
            aliases=("qwen3.5", "qwen3_5_9b"),
            default_max_tokens=4096,
            default_temperature=0.7,
            tags=("chat", "small"),
        ),
        ModelSpec(
            name="qwen3-8b",
            aliases=("qwen3", "qwen3_8b"),
            default_max_tokens=4096,
            default_temperature=0.7,
            tags=("chat", "small"),
        ),
        ModelSpec(
            name="qwen4-full",
            aliases=("qwen-4-full", "qwen4-large"),
            reasoning=True,
            default_max_tokens=16384,
            default_temperature=0.6,
            tags=("chat", "reasoning", "heavy"),
        ),
        ModelSpec(
            name="qwen-coder",
            aliases=("qwen2.5-coder", "qwen3-coder", "coder"),
            default_max_tokens=8192,
            default_temperature=0.2,
            tags=("code", "chat"),
        ),
        ModelSpec(
            name="deepseek-r1",
            aliases=("deepseek-r1-32b", "r1"),
            reasoning=True,
            default_max_tokens=8192,
            default_temperature=0.6,
            tags=("reasoning", "critic"),
        ),
        ModelSpec(
            name="phi4-mini",
            aliases=("gemma3-4b", "qwen3-4b", "mini"),
            default_max_tokens=2048,
            default_temperature=0.5,
            tags=("fast", "small", "chat"),
        ),
    )
}


def register_model(spec: ModelSpec) -> ModelSpec:
    """Register or replace *spec* in the global model registry."""
    _REGISTRY[spec.name] = spec
    return spec


def unregister_model(name: str) -> None:
    """Remove *name* from the registry if present."""
    _REGISTRY.pop(name, None)


def load_models_file(path: Optional[Union[str, Path]] = None) -> List[ModelSpec]:
    """Load model definitions from a JSON file (or ``LOCAL_SDK_MODELS_FILE``)."""
    target = (
        path
        or os.environ.get("LOCAL_SDK_MODELS_FILE")
        or ("models.json" if Path("models.json").is_file() else None)
    )
    if not target:
        return []
    file_path = Path(target)
    if not file_path.is_file():
        return []
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    entries = raw.get("models", raw) if isinstance(raw, dict) else raw
    loaded: List[ModelSpec] = []
    for item in entries:
        spec = ModelSpec(
            name=item["name"],
            aliases=tuple(item.get("aliases", ())),
            reasoning=bool(item.get("reasoning", False)),
            default_max_tokens=item.get("default_max_tokens"),
            default_temperature=item.get("default_temperature"),
            tags=tuple(item.get("tags", ("chat",))),
            supports_tools=bool(item.get("supports_tools", True)),
        )
        loaded.append(register_model(spec))
    return loaded


def save_model_to_file(spec: ModelSpec, path: Union[str, Path] = "models.json") -> Path:
    """Upsert *spec* into a JSON model config file and register it."""
    register_model(spec)
    file_path = Path(path)
    entries: List[Dict[str, Any]] = []
    if file_path.is_file():
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        entries = list(raw.get("models", raw) if isinstance(raw, dict) else raw)
    entry: Dict[str, Any] = {
        "name": spec.name,
        "aliases": list(spec.aliases),
        "tags": list(spec.tags),
        "reasoning": spec.reasoning,
        "supports_tools": spec.supports_tools,
    }
    if spec.default_max_tokens is not None:
        entry["default_max_tokens"] = spec.default_max_tokens
    if spec.default_temperature is not None:
        entry["default_temperature"] = spec.default_temperature
    entries = [e for e in entries if e.get("name") != spec.name] + [entry]
    file_path.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    return file_path


def discover_models(
    base_url: str = "http://localhost:8080/v1",
    *,
    timeout: float = 2.0,
    default_tags: tuple = ("chat",),
) -> List[ModelSpec]:
    """Query ``GET /v1/models`` and auto-register any unknown server models."""
    url = base_url.rstrip("/") + "/models"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    discovered: List[ModelSpec] = []
    for entry in payload.get("data", []):
        mid = str(entry.get("id", "")).strip()
        if not mid:
            continue
        try:
            get_model(mid)
            continue
        except UnknownModel:
            pass
        lower = mid.lower()
        is_reasoning = "think" in lower or "r1" in lower
        tags = tuple(default_tags) + (("reasoning",) if is_reasoning else ())
        spec = ModelSpec(name=mid, reasoning=is_reasoning, tags=tags, supports_tools=True)
        discovered.append(register_model(spec))
    return discovered


def list_models() -> tuple:
    """Return every registered model, in registry order."""
    return tuple(_REGISTRY[name] for name in _REGISTRY)


def get_model(name: str) -> ModelSpec:
    """Resolve *name* (or an alias) to a :class:`ModelSpec`."""
    for spec in _REGISTRY.values():
        if spec.matches(name):
            return spec
    known = ", ".join(sorted(_REGISTRY))
    raise UnknownModel(f"unknown model {name!r}; expected one of: {known}")


def route(
    task: str,
    *,
    prefer_reasoning: bool = False,
    prefer_small: bool = False,
    require_tools: bool = False,
) -> ModelSpec:
    """Pick a model for *task* based on registry tags.

    Falls back to ``qwen4`` when nothing matches, so routing never fails on a
    tag typo.
    """
    candidates = [
        spec
        for spec in _REGISTRY.values()
        if task in spec.tags and (not require_tools or spec.supports_tools)
    ]
    if not candidates:
        return get_model("qwen4")

    if prefer_reasoning:
        for spec in candidates:
            if spec.reasoning:
                return spec
    if prefer_small:
        for spec in candidates:
            if "small" in spec.tags:
                return spec
    return candidates[0]


@dataclass
class Model:
    """A model bound to a client, carrying its spec and defaults."""

    client: Any
    spec: ModelSpec = field(repr=True)

    def __init__(self, client: Any, name: str) -> None:
        self.client = client
        self.spec = get_model(name)

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def reasoning(self) -> bool:
        return self.spec.reasoning

    def chat(self, messages, **kwargs):
        """Send a chat completion through the owning client."""
        return self.client.chat(messages, model=self.name, **kwargs)

    def complete(self, prompt: str, **kwargs):
        """Send a single-prompt completion through the owning client."""
        return self.client.complete(prompt, model=self.name, **kwargs)


load_models_file()
