"""Demo: read-only workspace registry + PlannerWorkerOrchestrator audit workflow."""

from local_sdk import (
    Client,
    PlannerWorkerOrchestrator,
    build_workspace_registry,
    WorkerSpec,
)


def main() -> None:
    """Audit the current workspace with an explorer and a writer worker."""
    registry = build_workspace_registry(allow_edit=False)

    workers = [
        WorkerSpec(
            name="explorer",
            description="Inspects workspace files and symbols using read-only tools.",
            task="fast",
            registry=registry,
        ),
        WorkerSpec(
            name="writer",
            description="Summarises gathered facts into a clear, concise audit report.",
            task="code",
        ),
    ]

    client = Client()
    orch = PlannerWorkerOrchestrator(client, workers)
    result = orch.run(
        "Audit this workspace: map the package layout, then write a short "
        "audit report of its structure and public API."
    )

    print("\n=== Final Answer ===\n")
    print(result.answer)
    print("\n=== Telemetry ===\n")
    print(result.summary())


if __name__ == "__main__":
    main()