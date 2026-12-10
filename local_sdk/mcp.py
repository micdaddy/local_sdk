import asyncio

"""Stdio MCP (Model Context Protocol) client built on the standard library.

Spawns an MCP server as a subprocess, performs the JSON-RPC handshake over
stdin/stdout, and exposes helpers to list and call remote tools.
"""

import json
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from local_sdk.client import ClientError
from local_sdk.tools import ToolError, ToolRegistry


class AsyncStdioMCPClient:
    """Async counterpart to :class:`StdioMCPClient` backed by :func:`asyncio.to_thread`."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ) -> None:
        self._sync = StdioMCPClient(command, env=env, cwd=cwd)

    async def __aenter__(self) -> "AsyncStdioMCPClient":
        await asyncio.to_thread(self._sync.__enter__)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await asyncio.to_thread(self._sync.__exit__, *exc_info)

    async def list_tools(self) -> List[MCPToolSpec]:
        """Async counterpart to :meth:`StdioMCPClient.list_tools`."""
        return await asyncio.to_thread(self._sync.list_tools)

    async def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """Async counterpart to :meth:`StdioMCPClient.call_tool`."""
        return await asyncio.to_thread(self._sync.call_tool, name, arguments)

    async def register_into(
        self,
        registry: ToolRegistry,
        *,
        prefix: str = "",
        include: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Discover MCP tools asynchronously and register async handlers into *registry*."""
        specs = await self.list_tools()
        registered: List[str] = []
        for spec in specs:
            if include is not None and spec.name not in include:
                continue
            full_name = f"{prefix}{spec.name}"
            schema = spec.to_openai_schema(prefix=prefix)
            fn = self._make_async_dispatcher(spec.name)
            registry.register(fn, name=full_name, schema=schema)
            registered.append(full_name)
        return registered

    def _make_async_dispatcher(self, tool_name: str) -> Callable[..., Any]:
        async def _dispatch(**kwargs: Any) -> Any:
            return await self.call_tool(tool_name, kwargs)

        _dispatch.__name__ = tool_name
        return _dispatch


__all__ = [
    "AsyncStdioMCPClient",
    "MCPError",
    "MCPToolSpec",
    "StdioMCPClient",
]


class MCPError(ClientError):
    """Base class for errors raised by the stdio MCP client."""


@dataclass
class MCPToolSpec:
    """Metadata for a single tool exposed by an MCP server."""

    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)

    def to_openai_schema(self, prefix: str = "") -> Dict[str, Any]:
        """Convert to an OpenAI function-calling tool schema dict."""
        full_name = f"{prefix}{self.name}"
        function: Dict[str, Any] = {
            "name": full_name,
            "parameters": self.input_schema,
        }
        if self.description:
            function["description"] = self.description
        return {"type": "function", "function": function}


class StdioMCPClient:
    """Context manager that drives an MCP server over stdin/stdout.

    Usage::

        with StdioMCPClient(["my-mcp-server"]) as mcp:
            tools = mcp.list_tools()
            result = mcp.call_tool("greet", {"name": "world"})
    """

    PROTOCOL_VERSION = "2024-11-05"

    def __init__(
        self,
        command: Sequence[str],
        *,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ) -> None:
        self._command = list(command)
        self._env = env
        self._cwd = cwd
        self._proc: Optional[subprocess.Popen] = None
        self._id_counter = 0
        self._lock = threading.Lock()

    # -- context manager --------------------------------------------------

    def __enter__(self) -> "StdioMCPClient":
        try:
            self._proc = subprocess.Popen(
                self._command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self._env,
                cwd=self._cwd,
                text=True,
            )
        except Exception as exc:
            raise MCPError(f"failed to start MCP server: {exc}") from exc

        self._send_request(
            "initialize",
            {
                "protocolVersion": self.PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "local_sdk", "version": "0.1.0"},
            },
        )
        self._send_notification("notifications/initialized", {})
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self._proc is not None:
            try:
                self._proc.stdin.close()  # type: ignore[union-attr]
            except OSError:
                pass
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()

    # -- public API -------------------------------------------------------

    def list_tools(self) -> List[MCPToolSpec]:
        """Return the tools advertised by the MCP server."""
        result = self._send_request("tools/list", {})
        tools_raw = result.get("tools", []) if isinstance(result, dict) else []
        specs: List[MCPToolSpec] = []
        for t in tools_raw:
            specs.append(
                MCPToolSpec(
                    name=t.get("name", ""),
                    description=t.get("description", ""),
                    input_schema=t.get("inputSchema", {}),
                )
            )
        return specs

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """Invoke a remote tool and return its parsed result.

        Raises :class:`ToolError` when the server responds with ``isError: true``.
        """
        result = self._send_request(
            "tools/call",
            {
                "name": name,
                "arguments": arguments or {},
            },
        )
        if isinstance(result, dict) and result.get("isError"):
            text_parts = [
                block.get("text", "")
                for block in result.get("content", [])
                if isinstance(block, dict)
            ]
            raise ToolError(f"MCP tool {name!r} failed: {'; '.join(text_parts)}")
        content = result.get("content", []) if isinstance(result, dict) else []
        texts = [
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        if len(texts) == 1:
            return texts[0]
        return texts if texts else result

    def register_into(
        self,
        registry: ToolRegistry,
        *,
        prefix: str = "",
        include: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Register every (or selected) MCP tool into *registry*.

        Returns the list of tool names that were registered.
        """
        specs = self.list_tools()
        registered: List[str] = []
        for spec in specs:
            if include is not None and spec.name not in include:
                continue
            full_name = f"{prefix}{spec.name}"
            schema = spec.to_openai_schema(prefix=prefix)
            fn = self._make_dispatcher(spec.name)
            registry.register(fn, name=full_name, schema=schema)
            registered.append(full_name)
        return registered

    # -- internals --------------------------------------------------------

    def _make_dispatcher(self, tool_name: str) -> Callable[..., Any]:
        """Return a callable that forwards to :meth:`call_tool`."""

        def _dispatch(**kwargs: Any) -> Any:
            return self.call_tool(tool_name, kwargs)

        _dispatch.__name__ = tool_name
        return _dispatch

    def _next_id(self) -> int:
        with self._lock:
            self._id_counter += 1
            return self._id_counter

    def _send_request(self, method: str, params: Dict[str, Any]) -> Any:
        """Send a JSON-RPC request and return the ``result`` field."""
        msg_id = self._next_id()
        payload = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": method,
            "params": params,
        }
        self._write(payload)
        return self._read_response(msg_id)

    def _send_notification(self, method: str, params: Dict[str, Any]) -> None:
        """Send a JSON-RPC notification (no ``id``, no response expected)."""
        payload: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }
        self._write(payload)

    def _write(self, payload: Dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise MCPError("MCP server process is not running")
        line = json.dumps(payload)
        try:
            self._proc.stdin.write(line + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            raise MCPError(f"failed to write to MCP server: {exc}") from exc

    def _read_response(self, expected_id: int) -> Any:
        """Read lines from stdout until a JSON-RPC response with *expected_id* arrives."""
        if self._proc is None or self._proc.stdout is None:
            raise MCPError("MCP server process is not running")
        while True:
            line = self._proc.stdout.readline()
            if not line:
                raise MCPError("MCP server closed stdout unexpectedly")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                raise MCPError(f"invalid JSON from MCP server: {line!r}") from exc
            if msg.get("id") == expected_id:
                if "error" in msg:
                    err = msg["error"]
                    raise MCPError(f"MCP error {err.get('code', '?')}: {err.get('message', '?')}")
                return msg.get("result")
            # Notifications or responses to other ids are silently skipped.


class AsyncStdioMCPClient:
    """Async counterpart to :class:`StdioMCPClient` backed by :func:`asyncio.to_thread`."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ) -> None:
        self._sync = StdioMCPClient(command, env=env, cwd=cwd)

    async def __aenter__(self) -> "AsyncStdioMCPClient":
        await asyncio.to_thread(self._sync.__enter__)
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await asyncio.to_thread(self._sync.__exit__, *exc_info)

    async def list_tools(self) -> List[MCPToolSpec]:
        """Async counterpart to :meth:`StdioMCPClient.list_tools`."""
        return await asyncio.to_thread(self._sync.list_tools)

    async def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        """Async counterpart to :meth:`StdioMCPClient.call_tool`."""
        return await asyncio.to_thread(self._sync.call_tool, name, arguments)

    async def register_into(
        self,
        registry: ToolRegistry,
        *,
        prefix: str = "",
        include: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Discover MCP tools asynchronously and register async handlers into *registry*."""
        specs = await self.list_tools()
        registered: List[str] = []
        for spec in specs:
            if include is not None and spec.name not in include:
                continue
            full_name = f"{prefix}{spec.name}"
            schema = spec.to_openai_schema(prefix=prefix)
            fn = self._make_async_dispatcher(spec.name)
            registry.register(fn, name=full_name, schema=schema)
            registered.append(full_name)
        return registered

    def _make_async_dispatcher(self, tool_name: str) -> Callable[..., Any]:
        async def _dispatch(**kwargs: Any) -> Any:
            return await self.call_tool(tool_name, kwargs)

        _dispatch.__name__ = tool_name
        return _dispatch


__all__ = [
    "AsyncStdioMCPClient",
    "MCPError",
    "MCPToolSpec",
    "StdioMCPClient",
]
