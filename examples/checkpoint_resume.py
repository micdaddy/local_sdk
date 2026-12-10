"""Demo: PlannerWorkerOrchestrator checkpointing, interruption, and resume."""

import tempfile
from pathlib import Path

from local_sdk import (
    Client,
    OrchestrationEvent,
    PlannerWorkerOrchestrator,
    WorkerSpec,
)


def _log(event: OrchestrationEvent) -> None:
    """Print a live progress event as it happens."""
    worker = event.step.worker if event.step else "-"
    print(f"[{event.type}] worker={worker} model={event.model}")


def main() -> None:
    """Run a goal with a checkpoint, then resume from it with live event logging."""
    workers = [
        WorkerSpec(
            name="explorer",
            description="Inspects the repository layout and key modules.",
            task="fast",
        ),
        WorkerSpec(
            name="writer",
            description="Writes a concise summary of the findings.",
            task="code",
        ),
    ]

    client = Client()
    orch = PlannerWorkerOrchestrator(client, workers)
    goal = "Summarise the local_sdk package layout and describe its main entry points."

    with tempfile.TemporaryDirectory() as tmp:
        checkpoint_path = Path(tmp) / "orchestration.ckpt.json"

        print("=== Run with checkpoint ===")
        result = orch.run(goal, on_event=_log, checkpoint_path=checkpoint_path)

        print("\n=== Resume from checkpoint ===")
        resumed = orch.resume(checkpoint_path, on_event=_log)

    print("\n=== Final Answer ===\n")
    print(resumed.answer)
    print("\n=== Telemetry ===\n")
    print(resumed.summary())


if __name__ == "__main__":
    main()