"""Client SDK for a local OpenAI-compatible inference server."""

from local_sdk.client import (
    Client,
    ClientError,
    HTTPError,
    StructuredOutputError,
    TimeoutError,
    detect_image_mime,
)
from local_sdk.models import Model, ModelSpec, get_model, list_models
from local_sdk.tools import (
    ToolCall,
    ToolError,
    ToolLimitExceeded,
    ToolRegistry,
    ToolRunResult,
    run_tool_loop,
    tool_schema,
)

__all__ = [
    "Client",
    "ClientError",
    "HTTPError",
    "Model",
    "ModelSpec",
    "StructuredOutputError",
    "TimeoutError",
    "ToolCall",
    "ToolError",
    "ToolLimitExceeded",
    "ToolRegistry",
    "ToolRunResult",
    "detect_image_mime",
    "get_model",
    "list_models",
    "run_tool_loop",
    "tool_schema",
]

__version__ = "0.1.0"
