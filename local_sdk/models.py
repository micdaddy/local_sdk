"""Model registry and routing rules.

Every model the local server exposes is described here. Adding a model is a
matter of adding one :class:`ModelSpec` to ``_REGISTRY``.
"""

import json
import os
import re
import threading
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from local_sdk.ports import router_url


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

_REGISTRY_LOCK = threading.Lock()
_USER_MODELS: set = set()
"""Guards mutations and snapshot reads of :data:`_REGISTRY`."""


def _coerce_str_tuple(value: Any) -> tuple:
    """Coerce a JSON value into a tuple of non-empty stripped strings.

    A bare string (e.g. ``"aliases": "q5"``) becomes a one-element tuple
    instead of being exploded character by character.
    """
    if value is None:
        return ()
    if isinstance(value, str):
        stripped = value.strip()
        return (stripped,) if stripped else ()
    if isinstance(value, (list, tuple)):
        return tuple(str(v).strip() for v in value if str(v).strip())
    return ()


def register_model(spec: ModelSpec) -> ModelSpec:
    """Register or replace *spec* in the global model registry."""
    with _REGISTRY_LOCK:
        _REGISTRY[spec.name] = spec
    return spec


def unregister_model(name: str) -> None:
    """Remove *name* from the registry if present."""
    with _REGISTRY_LOCK:
        _REGISTRY.pop(name, None)


def load_models_file(path: Optional[Union[str, Path]] = None) -> List[ModelSpec]:
    """Load model definitions from a JSON file (or ``LOCAL_SDK_MODELS_FILE``)."""
    home_cfg = Path.home() / ".local_sdk" / "models.json"
    use_home = not os.environ.get("PYTEST_VERSION") and home_cfg.is_file()
    target = (
        path
        or os.environ.get("LOCAL_SDK_MODELS_FILE")
        or ("models.json" if Path("models.json").is_file() else None)
        or (home_cfg if use_home else None)
    )
    if not target:
        return []
    file_path = Path(target)
    if not file_path.is_file():
        return []
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {file_path}: {exc}") from exc
    entries = raw.get("models", raw) if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise ValueError(f"expected a list of models in {file_path}")
    loaded: List[ModelSpec] = []
    for idx, item in enumerate(entries):
        if not isinstance(item, dict) or not str(item.get("name", "")).strip():
            raise ValueError(f"model entry {idx} in {file_path} must be an object with 'name'")
        spec = ModelSpec(
            name=str(item["name"]).strip(),
            aliases=_coerce_str_tuple(item.get("aliases")),
            reasoning=bool(item.get("reasoning", False)),
            default_max_tokens=item.get("default_max_tokens"),
            default_temperature=item.get("default_temperature"),
            tags=_coerce_str_tuple(item.get("tags")) or ("chat",),
            supports_tools=bool(item.get("supports_tools", True)),
        )
        _USER_MODELS.add(spec.name)
        loaded.append(register_model(spec))
    return loaded


def default_models_file() -> Path:
    """Return the default persistent ``models.json`` location."""
    env = os.environ.get("LOCAL_SDK_MODELS_FILE")
    if env:
        return Path(env)
    if Path("models.json").is_file():
        return Path("models.json")
    return Path.home() / ".local_sdk" / "models.json"


_COMMON_DIR_NAMES = ("_MODELS", "models", "Models", "LLM", "llms", "GGUF")


def auto_model_roots() -> List[Path]:
    """Discover model folders across all drives, mount points, and common caches."""
    env_dirs = os.environ.get("LOCAL_SDK_MODEL_DIRS")
    if env_dirs:
        return [Path(p) for p in env_dirs.split(os.pathsep) if p.strip() and Path(p).exists()]
    roots: List[Path] = []

    def _add(p: Path) -> None:
        try:
            if p.is_dir() and p not in roots:
                roots.append(p)
        except OSError:
            pass

    if os.name == "nt":
        import ctypes

        windll = getattr(ctypes, "windll", None)
        mask = windll.kernel32.GetLogicalDrives() if windll is not None else 0
        for idx in range(26):
            if mask & (1 << idx):
                drive = Path(f"{chr(ord('A') + idx)}:\\")
                for sub in _COMMON_DIR_NAMES:
                    _add(drive / sub)
    else:
        for base in (Path("/mnt"), Path("/media"), Path("/Volumes")):
            try:
                if not base.is_dir():
                    continue
                mounts = list(base.iterdir())
            except OSError:
                continue
            for mount in mounts:
                for sub in _COMMON_DIR_NAMES:
                    _add(mount / sub)

    home = Path.home()
    for sub in (
        "_MODELS",
        "models",
        "Models",
        ".cache/huggingface/hub",
        ".lmstudio/models",
        ".cache/lm-studio/models",
        ".ollama/models",
    ):
        _add(home / sub)
    return roots


def save_model_to_file(spec: ModelSpec, path: Optional[Union[str, Path]] = None) -> Path:
    """Upsert *spec* into a JSON model config file and register it."""
    register_model(spec)
    file_path = Path(path) if path is not None else default_models_file()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    entries: List[Dict[str, Any]] = []
    if file_path.is_file():
        raw = json.loads(file_path.read_text(encoding="utf-8-sig"))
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
    tmp = file_path.with_name(f".{file_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, file_path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return file_path


_SHARD_RE = re.compile(r"-\d{5}-of-\d{5}$", re.IGNORECASE)


def _hf_snapshot_name(dirpath: Path) -> Optional[str]:
    """Extract a model name from a Hugging Face hub snapshot directory.

    ``.../models--org--name/snapshots/<revision>`` resolves to ``org/name``.
    Returns ``None`` when *dirpath* is not an HF snapshot directory.
    """
    parent = dirpath.parent
    if parent.name == "snapshots" and parent.parent.name.startswith("models--"):
        hub = parent.parent.name
        return hub[len("models--") :].replace("--", "/")
    return None


def _infer_spec(name: str, default_tags: tuple) -> ModelSpec:
    lower = name.lower()
    is_reasoning = bool(re.search(r"(?:^|[-_.])(think(?:ing)?|r1|qwen4)(?:$|[-_.])", lower))
    tags = list(default_tags)
    if is_reasoning and "reasoning" not in tags:
        tags.append("reasoning")
    if "coder" in lower and "code" not in tags:
        tags.append("code")
    if (
        any(k in lower for k in ("bf16", "fp16", "full", "35b", "70b", "72b"))
        and "heavy" not in tags
    ):
        tags.append("heavy")
    aliases = (lower,) if lower != name else ()
    return ModelSpec(
        name=name, aliases=aliases, reasoning=is_reasoning, tags=tuple(tags), supports_tools=True
    )


def scan_model_paths(
    paths: List[Union[str, Path]],
    *,
    default_tags: tuple = ("chat",),
) -> List[ModelSpec]:
    """Scan directories for GGUF files (collapsing shards) or HF folders without loading weights."""
    seen: List[str] = []
    for raw_root in paths:
        root = Path(raw_root)
        if not root.exists():
            continue
        if root.is_file() and root.suffix.lower() == ".gguf":
            stem = _SHARD_RE.sub("", root.stem)
            if not stem.lower().startswith("mmproj") and stem not in seen:
                seen.append(stem)
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "__pycache__"]
            ggufs = [
                f
                for f in filenames
                if f.lower().endswith(".gguf") and not f.lower().startswith("mmproj")
            ]
            if ggufs:
                for f in sorted(ggufs):
                    stem = _SHARD_RE.sub("", Path(f).stem)
                    if stem not in seen:
                        seen.append(stem)
            elif "config.json" in filenames and (
                Path(dirpath) != root
                or (root.parent != root and root.name not in _COMMON_DIR_NAMES)
            ):
                name = _hf_snapshot_name(Path(dirpath)) or Path(dirpath).name
                if name not in seen:
                    seen.append(name)

    discovered: List[ModelSpec] = []
    for name in seen:
        try:
            get_model(name)
            continue
        except UnknownModel:
            pass
        discovered.append(register_model(_infer_spec(name, default_tags)))
    return discovered


def discover_models(
    base_url: str = router_url("/v1"),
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
        inf = _infer_spec(mid, default_tags)
        spec = ModelSpec(
            name=mid,
            aliases=inf.aliases,
            reasoning=inf.reasoning,
            tags=inf.tags,
            supports_tools=True,
        )
        _USER_MODELS.add(spec.name)
        discovered.append(register_model(spec))
    return discovered


def list_models() -> tuple:
    """Return every registered model, in registry order."""
    with _REGISTRY_LOCK:
        return tuple(_REGISTRY.values())


def get_model(name: str) -> ModelSpec:
    """Resolve *name* (or an alias) to a :class:`ModelSpec`."""
    with _REGISTRY_LOCK:
        specs = list(_REGISTRY.values())
    ordered = sorted(specs, key=lambda s: (s.name not in _USER_MODELS, s.name != name))
    for spec in ordered:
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
    with _REGISTRY_LOCK:
        ordered = sorted(_REGISTRY.values(), key=lambda s: s.name not in _USER_MODELS)
        candidates = [
            spec
            for spec in ordered
            if task in spec.tags and (not require_tools or spec.supports_tools)
        ]
        if not candidates:
            if "qwen4" in _REGISTRY:
                return _REGISTRY["qwen4"]
            return next(iter(_REGISTRY.values()), ModelSpec(name="qwen4"))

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
