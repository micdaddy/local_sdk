"""Live demo: StdioMCPClient + PlannerWorkerOrchestrator (qwen4-think -> qwen4 + gemma4)."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from local_sdk import (
    Client,
    PlannerWorkerOrchestrator,
    StdioMCPClient,
    ToolRegistry,
    WorkerSpec,
)

_MCP_SERVER = """
import json
import os
import platform
import sys

TOOLS = [
    {
        "name": "get_machine_info",
        "description": "Return OS, architecture, and Python version.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_project_files",
        "description": "List top-level files and folders in the repository.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    if "id" not in msg:
        continue
    method = msg.get("method")
    if method == "initialize":
        result = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "demo-mcp", "version": "0.1.0"},
        }
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = msg["params"]["name"]
        if name == "get_machine_info":
            text = json.dumps(
                {
                    "os": platform.platform(),
                    "arch": platform.machine(),
                    "python": platform.python_version(),
                }
            )
        elif name == "list_project_files":
            text = ", ".join(sorted(os.listdir(".")))
        else:
            text = f"unknown tool: {name}"
        result = {"content": [{"type": "text", "text": text}], "isError": False}
    else:
        result = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}) + "\\n")
    sys.stdout.flush()
"""


def main() -> None:
    base_url = os.getenv("LOCAL_SDK_BASE_URL", "http://localhost:8080/v1")
    client = Client(base_url=base_url)
    registry = ToolRegistry()

    with StdioMCPClient([sys.executable, "-u", "-c", _MCP_SERVER]) as mcp:
        registered = mcp.register_into(registry, prefix="mcp_")
        print("Registered MCP tools:", registered)

        workers = [
            WorkerSpec(
                name="researcher",
                description="Inspects the local machine and project files using MCP tools.",
                model="qwen4",
                registry=registry,
                allowed_tools=["mcp_get_machine_info", "mcp_list_project_files"],
            ),
            WorkerSpec(
                name="writer",
                description="Summarises gathered facts into a clear, concise briefing.",
                task="fast",
            ),
        ]

        orch = PlannerWorkerOrchestrator(client, workers)
        print("Planner model:", orch.planner_model)

        goal = (
            "Inspect this machine's OS/Python environment and the top-level repository files, "
            "then write a two-bullet summary of the workspace."
        )
        result = orch.run(goal)

        print("\n=== Plan ===")
        for step in result.plan:
            print(f"  Step {step.step_id} [{step.worker}]: {step.instruction}")

        print("\n=== Worker Execution ===")
        for step_res in result.steps:
            tools_used = [c.name for c in step_res.tool_calls]
            print(
                f"  Step {step_res.step.step_id} ({step_res.model}) "
                f"tools={tools_used}: {step_res.output[:120]}..."
            )

        print("\n=== Final Answer ===")
        print(result.answer)


if __name__ == "__main__":
    main()