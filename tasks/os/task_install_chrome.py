

from bench_core.benchmark import TaskDefinition
from bench_core.state import FileExpectation, StateDefinition

description = """
The goal of this task is to install Chrome, using the Windows Installer.
One needs to open the Windows Installer, search for Chrome, and then install it.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by checking that the Chrome executable exists.
"""

verified_by = """
-
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="install-chrome",
        name="OS - Install Chrome",
        software="Chrome",
        is_legacy=False,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        generated_prompt_available=True,
        initial_state=StateDefinition(
            allow_unexpected_files=True,
            absent_files=[
                "Chrome\\Application\\chrome.exe",
            ],
        ),
        goal_state=StateDefinition(
            allow_unexpected_files=True,
            present_files=[
                FileExpectation(path="Chrome\\Application\\chrome.exe")
            ],
        ),
        failure_state=StateDefinition(
            allow_unexpected_files=True,
            absent_files=[
                "Chrome\\Application\\chrome.exe",
            ],
        ),
        working_directory="C:\\Program Files\\Google\\",
    )
