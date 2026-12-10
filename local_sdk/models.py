"""Model registry and routing rules.

Every model the local server exposes is described here. Adding a model is a
matter of adding one :class:`ModelSpec` to ``_REGISTRY``.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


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
) -> ModelSpec:
    """Pick a model for *task* based on registry tags.

    Falls back to ``qwen4`` when nothing matches, so routing never fails on a
    tag typo.
    """
    candidates = [spec for spec in _REGISTRY.values() if task in spec.tags]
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
