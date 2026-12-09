"""Live end-to-end smoke test for the stdio MCP client and the tool loop.

Spawns a tiny inline MCP server as a subprocess, registers its two tools
(``get_machine_info`` and ``list_project_files``) into a :class:`ToolRegistry`,
and runs :func:`run_tool_loop` against a real inference server.

Requires a running OpenAI-compatible server; point at it with ``LOCAL_SDK_BASE_URL``::

    python examples/mcp_smoke_test.py
"""

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

# Allow running straight from a checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from local_sdk.client import Client  # noqa: E402
from local_sdk.mcp import StdioMCPClient  # noqa: E402
from local_sdk.tools import ToolRegistry, run_tool_loop  # noqa: E402

MODEL = "qwen4"
BASE_URL = os.getenv("LOCAL_SDK_BASE_URL", "http://localhost:8080/v1")

#: The inline MCP server. It speaks line-delimited JSON-RPC on stdin/stdout and
#: exposes two read-only tools so the smoke test never mutates the workspace.
_MCP_SERVER = r"""
import json, os, platform, sys

TOOLS = [
    {"name": "get_machine_info", "description": "Return CPU, OS and Python version of this machine.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_project_files", "description": "List files in a directory, optionally filtered by extension.",
     "inputSchema": {"type": "object",
                     "properties": {"directory": {"type": "string", "description": "Directory to list"},
                                    "extension": {"type": "string", "description": "Only keep files with this suffix"}},
                     "required": ["directory"]}},
]


def get_machine_info():
    return {"platform": platform.platform(), "machine": platform.machine(),
            "processor": platform.processor(), "python": platform.python_version()}


def list_project_files(directory=".", extension=""):
    path = os.path.abspath(os.path.expanduser(directory))
    if not os.path.isdir(path):
        return {"error": "not a directory: %s" % path}
    names = sorted(os.listdir(path))
    if extension:
        suffix = extension if extension.startswith(".") else "." + extension
        names = [n for n in names if n.endswith(suffix)]
    return {"directory": path, "count": len(names), "files": names[:50]}


HANDLERS = {"get_machine_info": get_machine_info, "list_project_files": list_project_files}


def send(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def reply(msg_id, result):
    send({"jsonrpc": "2.0", "id": msg_id, "result": result})


def fail(msg_id, code, message):
    send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method, msg_id = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            reply(msg_id, {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                           "serverInfo": {"name": "smoke-mcp-server", "version": "0.1.0"}})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            reply(msg_id, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name", "")
            handler = HANDLERS.get(name)
            if handler is None:
                fail(msg_id, -32601, "unknown tool: %s" % name)
                continue
            try:
                value = handler(**(params.get("arguments") or {}))
            except Exception as exc:
                reply(msg_id, {"isError": True, "content": [{"type": "text", "text": str(exc)}]})
                continue
            reply(msg_id, {"content": [{"type": "text", "text": json.dumps(value, default=str)}]})
        elif msg_id is not None:
            fail(msg_id, -32601, "method not found: %s" % method)


if __name__ == "__main__":
    main()
"""


def _banner(text: str) -> None:
    """Print a section header."""
    print(f"\n=== {text} ===")


def main() -> int:
    _banner("spawning inline MCP server")
    command = [sys.executable, "-u", "-c", _MCP_SERVER]
    print(" ".join(command[:3]) + " <inline server>")

    with StdioMCPClient(command) as mcp:
        specs = mcp.list_tools()
        print(f"advertised tools: {[spec.name for spec in specs]}")
        if not specs:
            print("MCP server advertised no tools", file=sys.stderr)
            return 1

        registry = ToolRegistry()
        names = mcp.register_into(registry, prefix="mcp_")
        print(f"registered into ToolRegistry: {names}")

        _banner("direct tool call (no model involved)")
        info = mcp.call_tool("get_machine_info")
        print(f"get_machine_info -> {info}")

        _banner(f"run_tool_loop against {BASE_URL} (model={MODEL})")
        client = Client(base_url=BASE_URL)
        prompt = (
            "Use the mcp_ tools to report this machine's platform and the number of "
            "files in the current directory. Answer in one short sentence."
        )
        print(f"prompt: {prompt}")
        result = run_tool_loop(
            client,
            prompt,
            registry,
            model=MODEL,
            system="You are a smoke test assistant. Prefer tools over guessing.",
            max_steps=4,
        )

        print(f"steps: {result.steps}")
        for call in result.calls:
            status = f"error: {call.error}" if call.error else "ok"
            print(f"  tool_call {call.name} [{status}] args={call.arguments}")
        print(f"model: {result.model}")
        print(f"answer: {result.content.strip()}")

        if not result.calls:
            print("model made no tool calls; the loop never exercised MCP", file=sys.stderr)
            return 1

    _banner("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
