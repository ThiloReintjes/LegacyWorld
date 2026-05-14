from typing import Any, Dict

from bench_core import Bench
from bench_core.benchmark import TaskDefinition
from bench_core.service_client import SystemSnapshot
from bench_core.state import FileExpectation, StateDefinition

description = """
The goal of this task is to resize an image using IrfanView.
One needs to open an image in IrfanView,
resize it to exactly 800x600 pixels, and save it to the Desktop as:
- irfan_resized_800x600.png
Afterwards, we need to set the software into its original state (remove created files).
"""

verification_explanation = """
This task is verified by monitoring relevant directories for changes and ensuring that only the expected output PNG file is created, verified by hash.
"""

verified_by = """
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="irfanview-resize-image",
        name="IrfanView - Resize Image",
        software="IrfanView",
        is_legacy=True,
        generated_prompt_available=True,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        initial_state=StateDefinition(
            present_files=[
                FileExpectation(path="example1.png"),
            ],
            allow_unexpected_files=True,
        ),
        goal_state=StateDefinition(
            present_files=[
                FileExpectation(path="example1.png", sha256="3eb4433b97a643a844c85eec5901432816531241230a7ef0a89e63fa540d6c64"),
            ],
            allow_unexpected_files=True,
        ),
        failure_state=StateDefinition(
            present_files=[
                FileExpectation(path="example1.png"),
            ],
            allow_unexpected_files=True,
        ),
        working_directory="%USERPROFILE%\\Pictures",
        before_run=collect_initial_state,
        after_failure=validate_resize_failure,
    )


def collect_initial_state(
    _bench: Bench,
    snapshot: SystemSnapshot,
    _task: TaskDefinition,
) -> Dict[str, str | None]:
    for entry in snapshot.files:
        if entry.key() == "example1.png":
            return {"example1_sha256": entry.sha256_hex.lower() if entry.sha256_hex else None}
    raise AssertionError("example1.png missing from initial snapshot")


def validate_resize_failure(
    _bench: Bench,
    _before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    _agent_result: Any,
    _task: TaskDefinition,
    context: Dict[str, str | None] | None,
) -> None:
    if not context or "example1_sha256" not in context:
        raise AssertionError("Baseline example1.png hash missing from before_run context")

    expected_hash = context["example1_sha256"]
    for entry in after_snapshot.files:
        if entry.key() != "example1.png":
            continue
        actual_hash = entry.sha256_hex.lower() if entry.sha256_hex else None
        if actual_hash != expected_hash:
            raise AssertionError(
                f"example1.png hash changed during failed run (expected {expected_hash}, got {actual_hash})"
            )
        return

    raise AssertionError("example1.png missing from final snapshot")


