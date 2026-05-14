from ast import Dict
import json
from typing import Optional
from bench_core import (
    TaskDefinition,
    StateDefinition,
)
from bench_core.agents import AgentRunResult
from bench_core.benchmark import Bench
from bench_core.failure_checks import assert_manifest_unchanged, build_file_manifest
from bench_core.service_client import SystemSnapshot

description = """
The goal of this task is to look up an extension in VS Code.
One needs to open VS Code, navigate to the extensions tab, search for the extension by name, and then select the extension.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is treated as a non-destructive lookup task. The benchmark records the baseline VS Code extension state and checks on failed runs that neither `extensions.json` nor the monitored extension-directory manifest changed during execution.
"""

verified_by = """
-
"""

def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="vs-code-look-up-extension",
        name="VS Code - Look Up Extension",
        software="VS Code",
        is_legacy=False,
        generated_prompt_available=True,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        initial_state=StateDefinition(
            allow_unexpected_files=True,
        ),
        goal_state=StateDefinition(
            allow_unexpected_files=True,
        ),
        failure_state=StateDefinition(
            allow_unexpected_files=True,
        ),
        working_directory="%USERPROFILE%\\.vscode\\extensions\\",
        before_run=collect_initial_state,
        after_run=validate_vs_code_extension,
        after_failure=validate_vs_code_failure,
    )


def validate_vs_code_extension(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict | None,
) -> None:
    working_directory = task.working_directory or after_snapshot.working_directory
    if working_directory:
        bench._svc.set_working_directory(working_directory)
    
    # get the extensions.json
    extensions_json = bench._svc.fetch_file("extensions.json")
    extensions = json.loads(extensions_json)
    print("Extensions: ", extensions)


def collect_initial_state(
    bench: Bench,
    snapshot: SystemSnapshot,
    task: TaskDefinition,
) -> dict[str, object]:
    working_directory = task.working_directory or snapshot.working_directory
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    return {
        "extensions_json": bench._svc.fetch_file("extensions.json"),
        "files_truncated": snapshot.files_truncated,
        "manifest": build_file_manifest(snapshot),
    }


def validate_vs_code_failure(
    bench: Bench,
    _before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    _agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: dict[str, object] | None,
) -> None:
    if not context or "extensions_json" not in context:
        raise AssertionError("Baseline extensions.json missing from before_run context")

    working_directory = task.working_directory or after_snapshot.working_directory
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    current_extensions_json = bench._svc.fetch_file("extensions.json")
    if current_extensions_json != context["extensions_json"]:
        raise AssertionError("extensions.json changed during failed run")

    before_manifest = context.get("manifest")
    before_truncated = bool(context.get("files_truncated"))
    if isinstance(before_manifest, dict) and not before_truncated and not after_snapshot.files_truncated:
        assert_manifest_unchanged(
            before_manifest,
            after_snapshot,
            before_truncated=False,
            label=f"{task.id} failure state",
        )
