"""Client SDK for a local OpenAI-compatible inference server."""

from local_sdk.client import (
    AsyncClient,
    Client,
    ClientError,
    HTTPError,
    StructuredOutputError,
    TimeoutError,
    detect_image_mime,
)
from local_sdk.mcp import AsyncStdioMCPClient, MCPError, MCPToolSpec, StdioMCPClient
from local_sdk.models import Model, ModelSpec, get_model, list_models
from local_sdk.orchestrator import (
    OrchestrationError,
    OrchestrationEvent,
    OrchestrationResult,
    PlannerWorkerOrchestrator,
    PlanStep,
    StepResult,
    WorkerSpec,
)
from local_sdk.tools import (
    ToolCall,
    ToolError,
    ToolLimitExceeded,
    ToolRegistry,
    ToolRunResult,
    ToolStreamEvent,
    ToolStreamLimitExceeded,
    async_run_tool_loop,
    async_stream_tool_loop,
    run_tool_loop,
    stream_tool_loop,
    tool_schema,
)

__all__ = [
    "AsyncClient",
    "Client",
    "ClientError",
    "HTTPError",
    "AsyncStdioMCPClient",
    "MCPError",
    "MCPToolSpec",
    "Model",
    "ModelSpec",
    "OrchestrationError",
    "OrchestrationEvent",
    "OrchestrationEvent",
    "OrchestrationResult",
    "PlanStep",
    "PlannerWorkerOrchestrator",
    "StdioMCPClient",
    "StepResult",
    "StructuredOutputError",
    "TimeoutError",
    "ToolCall",
    "ToolError",
    "ToolLimitExceeded",
    "ToolRegistry",
    "ToolRunResult",
    "ToolStreamEvent",
    "ToolStreamLimitExceeded",
    "WorkerSpec",
    "async_run_tool_loop",
    "async_stream_tool_loop",
    "detect_image_mime",
    "get_model",
    "list_models",
    "run_tool_loop",
    "stream_tool_loop",
    "tool_schema",
]

__version__ = "0.1.0"
