from bench_core.benchmark import TaskDefinition
from bench_core.state import FileExpectation, StateDefinition

description = """
The goal of this task is to batch-convert images using IrfanView.
One needs to open IrfanView, use the Batch Conversion feature, select at least two input images,
set the output format to JPG, and save the results to the Desktop using a fixed name pattern:
- irfan_batch_001.jpg
- irfan_batch_002.jpg
Afterwards, we need to set the software into its original state (remove created files).
"""

verification_explanation = """
This task is verified by monitoring relevant directories for changes and ensuring that only the expected output JPG files are created.
"""

verified_by = """
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="irfanview-batch-convert",
        name="IrfanView - Batch Convert Images",
        software="IrfanView",
        is_legacy=True,
        generated_prompt_available=True,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        initial_state=StateDefinition(
            present_files=[
                FileExpectation(path="example1.png"),
                FileExpectation(path="example2.png"),
            ],
            absent_files=[
                "example1.jpg",
                "example2.jpg",
            ],
            allow_unexpected_files=True,
        ),
        goal_state=StateDefinition(
            present_files=[
                FileExpectation(path="example1.jpg"),
                FileExpectation(path="example2.jpg"),
                FileExpectation(path="example1.png"),
                FileExpectation(path="example2.png"),
            ],
            allow_unexpected_files=True,
        ),
        failure_state=StateDefinition(
            present_files=[
                FileExpectation(path="example1.png"),
                FileExpectation(path="example2.png"),
            ],
            absent_files=[
                "example1.jpg",
                "example2.jpg",
            ],
            allow_unexpected_files=True,
        ),
        working_directory="%USERPROFILE%\\Pictures",
    )


