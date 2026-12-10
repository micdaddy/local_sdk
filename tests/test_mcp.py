"""Offline tests for :mod:`local_sdk.mcp` using a mocked subprocess."""

import json
import subprocess
from typing import Any, List
from unittest.mock import MagicMock, patch

import pytest

from local_sdk.mcp import MCPError, MCPToolSpec, StdioMCPClient
from local_sdk.tools import ToolError, ToolRegistry


def _rpc_response(msg_id: int, result: Any) -> str:
    """Build a JSON-RPC response line."""
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result})


def _rpc_error(msg_id: int, code: int, message: str) -> str:
    """Build a JSON-RPC error response line."""
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def _make_mock_proc(responses: List[str]) -> MagicMock:
    """Create a mock Popen whose stdout yields *responses* one line at a time."""
    proc = MagicMock(spec=subprocess.Popen)
    proc.stdin = MagicMock()
    proc.stdout = MagicMock()
    proc.stderr = MagicMock()
    proc.stdout.readline.side_effect = list(responses)
    return proc


def _start_client(responses: List[str]) -> StdioMCPClient:
    """Patch Popen, enter the context manager, and return the client."""
    proc = _make_mock_proc(responses)
    with patch("local_sdk.mcp.subprocess.Popen", return_value=proc):
        client = StdioMCPClient(["fake-server"])
        client.__enter__()
    return client


# -- MCPToolSpec -----------------------------------------------------------


class TestMCPToolSpec:
    def test_to_openai_schema_basic(self):
        spec = MCPToolSpec(
            name="greet",
            description="Say hello",
            input_schema={"type": "object", "properties": {"name": {"type": "string"}}},
        )
        schema = spec.to_openai_schema()
        assert schema["type"] == "function"
        assert schema["function"]["name"] == "greet"
        assert schema["function"]["description"] == "Say hello"
        assert schema["function"]["parameters"]["type"] == "object"

    def test_to_openai_schema_no_description(self):
        spec = MCPToolSpec(name="ping")
        schema = spec.to_openai_schema()
        assert "description" not in schema["function"]


# -- StdioMCPClient lifecycle -----------------------------------------------


class TestStdioMCPClient:
    def test_initialize_handshake(self):
        responses = [
            _rpc_response(1, {"protocolVersion": "2024-11-05", "capabilities": {}}),
        ]
        proc = _make_mock_proc(responses)
        with patch("local_sdk.mcp.subprocess.Popen", return_value=proc):
            client = StdioMCPClient(["fake-server"])
            client.__enter__()
            # Verify initialize was written
            written = proc.stdin.write.call_args_list
            init_msg = json.loads(written[0][0][0].strip())
            assert init_msg["method"] == "initialize"
            # Verify notifications/initialized was written
            notif_msg = json.loads(written[1][0][0].strip())
            assert notif_msg["method"] == "notifications/initialized"
            assert "id" not in notif_msg
            client.__exit__(None, None, None)

    def test_list_tools(self):
        responses = [
            _rpc_response(1, {"protocolVersion": "2024-11-05", "capabilities": {}}),
            _rpc_response(
                2,
                {
                    "tools": [
                        {
                            "name": "add",
                            "description": "Add two numbers",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                                "required": ["a", "b"],
                            },
                        },
                    ],
                },
            ),
        ]
        client = _start_client(responses)
        tools = client.list_tools()
        assert len(tools) == 1
        assert tools[0].name == "add"
        assert tools[0].description == "Add two numbers"
        assert tools[0].input_schema["type"] == "object"

    def test_call_tool_success(self):
        responses = [
            _rpc_response(1, {"protocolVersion": "2024-11-05", "capabilities": {}}),
            _rpc_response(
                2,
                {
                    "content": [{"type": "text", "text": "hello world"}],
                },
            ),
        ]
        client = _start_client(responses)
        result = client.call_tool("greet", {"name": "world"})
        assert result == "hello world"

    def test_call_tool_is_error_raises_tool_error(self):
        responses = [
            _rpc_response(1, {"protocolVersion": "2024-11-05", "capabilities": {}}),
            _rpc_response(
                2,
                {
                    "isError": True,
                    "content": [{"type": "text", "text": "something went wrong"}],
                },
            ),
        ]
        client = _start_client(responses)
        with pytest.raises(ToolError, match="something went wrong"):
            client.call_tool("fail_me", {})

    def test_json_rpc_error_raises_mcp_error(self):
        responses = [
            _rpc_response(1, {"protocolVersion": "2024-11-05", "capabilities": {}}),
            _rpc_error(2, -32601, "Method not found"),
        ]
        client = _start_client(responses)
        with pytest.raises(MCPError, match="Method not found"):
            client.call_tool("nonexistent", {})

    def test_register_into(self):
        responses = [
            _rpc_response(1, {"protocolVersion": "2024-11-05", "capabilities": {}}),
            _rpc_response(
                2,
                {
                    "tools": [
                        {
                            "name": "alpha",
                            "description": "First",
                            "inputSchema": {"type": "object"},
                        },
                        {
                            "name": "beta",
                            "description": "Second",
                            "inputSchema": {"type": "object"},
                        },
                    ],
                },
            ),
        ]
        client = _start_client(responses)
        registry = ToolRegistry()
        names = client.register_into(registry, prefix="mcp_")
        assert sorted(names) == ["mcp_alpha", "mcp_beta"]
        assert len(registry) == 2
        schemas = registry.schemas()
        assert schemas[0]["function"]["name"] == "mcp_alpha"
        assert schemas[1]["function"]["name"] == "mcp_beta"

    def test_register_into_with_include_filter(self):
        responses = [
            _rpc_response(1, {"protocolVersion": "2024-11-05", "capabilities": {}}),
            _rpc_response(
                2,
                {
                    "tools": [
                        {"name": "alpha", "inputSchema": {"type": "object"}},
                        {"name": "beta", "inputSchema": {"type": "object"}},
                    ],
                },
            ),
        ]
        client = _start_client(responses)
        registry = ToolRegistry()
        names = client.register_into(registry, include=["alpha"])
        assert names == ["alpha"]
        assert len(registry) == 1

    def test_popen_failure_raises_mcp_error(self):
        with patch("local_sdk.mcp.subprocess.Popen", side_effect=FileNotFoundError("no such file")):
            client = StdioMCPClient(["nonexistent"])
            with pytest.raises(MCPError, match="failed to start"):
                client.__enter__()

    def test_stdout_closed_raises_mcp_error(self):
        # No spec= here: Popen's stdout is assigned in __init__, so a spec'd
        # mock would not auto-create it and the None guard would fire first.
        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout.readline.return_value = ""
        proc.stderr = MagicMock()
        with patch("local_sdk.mcp.subprocess.Popen", return_value=proc):
            client = StdioMCPClient(["fake-server"])
            with pytest.raises(MCPError, match="closed stdout"):
                client.__enter__()


def test_async_stdio_mcp_client_discovers_and_calls_tools() -> None:
    import asyncio
    import sys

    from local_sdk import AsyncStdioMCPClient, ToolRegistry

    server = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if 'id' not in m: continue\n"
        "    if m['method'] == 'initialize': res = {'protocolVersion': '2024-11-05'}\n"
        "    elif m['method'] == 'tools/list':\n"
        "        res = {'tools': [{'name': 'ping', 'description': 'Ping', "
        "'inputSchema': {'type': 'object', 'properties': {'msg': {'type': 'string'}}}}]}\n"
        "    elif m['method'] == 'tools/call':\n"
        "        msg = m['params']['arguments']['msg']\n"
        "        res = {'content': [{'type': 'text', 'text': f'pong:{msg}'}]}\n"
        "    out = json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': res})\n"
        "    sys.stdout.write(out + '\\n')\n"
        "    sys.stdout.flush()\n"
    )

    async def _run() -> None:
        reg = ToolRegistry()
        async with AsyncStdioMCPClient([sys.executable, "-u", "-c", server]) as mcp:
            names = await mcp.register_into(reg, prefix="mcp_")
            assert names == ["mcp_ping"]
            out = await reg.dispatch("mcp_ping", {"msg": "hi"})
            assert out == "pong:hi"

    asyncio.run(_run())
