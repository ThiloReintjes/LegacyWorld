
from bench_core.benchmark import TaskDefinition
from bench_core.failure_checks import collect_working_directory_manifest, validate_working_directory_unchanged
from bench_core.state import StateDefinition

description = """
The goal of this task is to open VS Code.
One needs to launch Visual Studio Code from the desktop and close the initial Welcome tab so that the application is left in a usable editor state.
"""

verification_explanation = """
This task is treated as a setup task. Failed runs are checked against a pre-run manifest of the monitored working directory so that unexpected file-system changes are detected; successful runs rely on the agent completing the opening sequence without triggering such failure signals.
"""

verified_by = """
-
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="open-vs-code",
        name="VS Code - Open VS Code",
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
        working_directory="%USERPROFILE%\\Desktop\\Reports",
        before_run=collect_working_directory_manifest,
        after_failure=validate_working_directory_unchanged,
    )
