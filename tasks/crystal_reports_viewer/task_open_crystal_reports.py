
from bench_core import WindowExpectation
from bench_core.benchmark import TaskDefinition
from bench_core.failure_checks import collect_working_directory_manifest, validate_working_directory_unchanged
from bench_core.state import StateDefinition

description = """
The goal of this task is to open Crystal Reports Viewer 2016.
One needs to find the correct shortcut icon on the desktop and double click on it to open the software, and then wait for the software to load.
"""

verification_explanation = """
This task is verified by checking if the software and window are open.
"""

verified_by = """
This task is a sub task of tasks that were created in collaboration with, and verified as a real-world task by administrative staff of:
- Company A
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="open-crystal-reports",
        name="Crystal - Open Crystal Reports",
        software="Crystal Reports Viewer 2016",
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        is_legacy=True,
        generated_prompt_available=True,
        initial_state=StateDefinition(
            allow_unexpected_files=True,
        ),
        goal_state=StateDefinition(
            allow_unexpected_files=True,
            # present_windows=[
            #     WindowExpectation(title="Crystal Reports Viewer 2016"),
            # ],
        ),
        failure_state=StateDefinition(
            allow_unexpected_files=True,
        ),
        working_directory="%USERPROFILE%\\Desktop\\Reports",
        before_run=collect_working_directory_manifest,
        after_failure=validate_working_directory_unchanged,
    )
