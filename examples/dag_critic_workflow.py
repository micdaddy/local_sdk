"""Demonstrate parallel DAG fan-out/gather and critic revision loops."""

import asyncio
from pathlib import Path

from local_sdk import AsyncClient, PlannerWorkerOrchestrator, ToolRegistry, WorkerSpec


def list_repo_files(subdir: str = ".") -> str:
    """List Python and Markdown files under *subdir* relative to the workspace."""
    root = Path(subdir).resolve()
    files = sorted(
        p.relative_to(Path.cwd()).as_posix()
        for p in root.rglob("*")
        if p.is_file() and p.suffix in {".py", ".md", ".toml"}
    )
    return "\n".join(files[:40]) or "(no matching files)"


async def main() -> None:
    """Run a multi-agent workflow with parallel workers and a reasoning critic."""
    registry = ToolRegistry([list_repo_files])

    workers = [
        WorkerSpec(
            name="explorer",
            description="Inspects workspace files quickly using local tools.",
            task="fast",
            registry=registry,
        ),
        WorkerSpec(
            name="coder",
            description="Analyses code architecture and writes technical summaries.",
            task="code",
            reviewer="critic",
            review_criteria="Cite concrete module names and avoid vague claims.",
            max_revisions=2,
        ),
        WorkerSpec(
            name="critic",
            description="Reviews worker drafts for accuracy and completeness.",
            task="critic",
        ),
    ]

    async with AsyncClient() as client:
        orch = PlannerWorkerOrchestrator(
            client,
            workers,
            max_parallel_workers=4,
        )
        result = await orch.async_run(
            "Inspect local_sdk/ and tests/ in parallel, then summarize the architecture.",
            on_event=lambda e: print(f"[{e.type}] model={e.model} step={e.step}"),
        )
        print("\n=== Final Answer ===\n")
        print(result.answer)


if __name__ == "__main__":
    asyncio.run(main())
