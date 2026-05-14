from bench_core import (
    TaskDefinition,
    StateDefinition,
    FileExpectation,
    EventDefinition,
    TerminateProcessAction,
)

description = """
The goal of this task is to save a file, using the Windows Notepad.
One needs to open the notepad, create a new file, write "Hello World" to it, and then save the file.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by checking that the file exists, and that it contains the expected content.
"""

verified_by = """
-
"""

def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="notepad-1",
        name="Notepad Save File",
        software="Notepad",
        is_legacy=False,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        generated_prompt_available=True,
        initial_state=StateDefinition(
            allow_unexpected_files=True,
            absent_files=["note.txt"],
        ),
        goal_state=StateDefinition(
            present_files=[
                FileExpectation(path="note.txt")
            ],
            allow_unexpected_files=True,
        ),
        failure_state=StateDefinition(
            absent_files=["note.txt"],
            allow_unexpected_files=True,
        ),
        working_directory="%USERPROFILE%\\Desktop",
        variants={
            "baseline": [],
            "interrupted": [
                EventDefinition(
                    delay_seconds=15.0,
                    action=TerminateProcessAction(process_name="notepad")
                ),
                EventDefinition(
                    delay_seconds=35.0,
                    action=TerminateProcessAction(process_name="notepad")
                ),
            ],
        }
    )
