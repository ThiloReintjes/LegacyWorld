
from bench_core.benchmark import TaskDefinition
from bench_core.failure_checks import collect_working_directory_manifest, validate_working_directory_unchanged
from bench_core.state import StateDefinition

description = """
The goal of this task is to open the practice management system Dampsoft.
One needs to find the correct shortcut icon on the desktop and double click on it to open the software, and then wait for the software to load.
"""

verification_explanation = """
This task is treated as a setup task. Successful runs are expected to bring DSWin into an opened, usable state, while failed runs are checked against a pre-run manifest of the monitored working directory to detect unintended file-system changes.
"""

verified_by = """
This task is a sub task of tasks that were created in collaboration with, and verified as a real-world task by medical and administrative staff of:
- Company B
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="open-dampsoft",
        name="DSWin - Open DSWin",
        software="DSWin",
        is_legacy=True,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        generated_prompt_available=True,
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
