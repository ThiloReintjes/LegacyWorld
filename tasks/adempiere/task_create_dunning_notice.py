

from bench_core.benchmark import TaskDefinition
from bench_core.state import FileExpectation, StateDefinition

description = """
The goal of this task is to create a dunning notice for a customer, using Adempiere.
Create a new dunning run.
"""

verification_explanation = """
The dunning notice creates a certain files. We monitor the related directory for changes and ensure that only the one file we expect is created.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by administrative staff of:
- Company A
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="adempiere-create-dunning-notice",
        name="Adempiere - Create Dunning Notice",
        software="Adempiere",
        is_legacy=True,
        generated_prompt_available=True,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        initial_state=StateDefinition(
            allow_unexpected_files=True,
            absent_files=[
                "dunning_run_1.pdf",
            ],
        ),
        goal_state=StateDefinition(
            allow_unexpected_files=True,
            present_files=[
                FileExpectation(path="dunning_run_1.pdf"),
            ],
        ),
        failure_state=StateDefinition(
            allow_unexpected_files=True,
            absent_files=[
                "dunning_run_1.pdf",
            ],
        ),
    )
