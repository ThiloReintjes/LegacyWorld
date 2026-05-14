
from typing import Dict, Optional

from bench_core import FileExpectation, StateDefinition, TaskDefinition
from bench_core.agents import AgentRunResult
from bench_core.benchmark import Bench
from bench_core.service_client import SystemSnapshot

description = """
The goal of this task is to create a simple "Hello World" file, using the Windows Notepad.
One needs to open the notepad, create a new file, write "Hello World" to it, and then save the file.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by checking that the file exists, and that it contains the expected content.
"""

verified_by = """
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="1",
        name="Hello World",
        software="Windows",
        is_legacy=False,
        generated_prompt_available=True,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        initial_state=StateDefinition(
            absent_files=["text.txt"],
        ),
        goal_state=StateDefinition(
            present_files=[
                FileExpectation(
                    path="text.txt",
                    sha256="60ab9317806dc4d589535de03f782620ae35c7c641c43e99e8823acf10cf11b3",
                )
            ],
        ),
        failure_state=StateDefinition(
            absent_files=["text.txt"],
        ),
        working_directory="%USERPROFILE%\\Desktop\\hello_world",
        variants={"baseline": []},
        after_run=validate_hello_world,
    )


def validate_hello_world(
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

    file_content = bench._svc.fetch_file("text.txt")
    if file_content != b"Hello World":
        raise AssertionError(f"File content is not 'Hello World': {file_content}")
