

from bench_core.benchmark import TaskDefinition
from bench_core.state import FileExpectation, StateDefinition

description = """
The goal of this task is to export a qurterly report as a PDF file, using Crystal Reports Viewer 2016.
One needs to open the software, load the correct report by navigating through windows explorer, and then export the report as a PDF file.
"""

verification_explanation = """
This task is verified by checking that the exported PDF file exists.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by administrative staff of:
- Company A
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="export-pdf",
        name="Crystal - Create PDF",
        software="Crystal Reports Viewer 2016",
        description=description,
        is_legacy=True,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        generated_prompt_available=True,
        initial_state=StateDefinition(
            absent_files=[
                "Inventory_Status_Report.pdf"
            ]
        ),
        goal_state=StateDefinition(
            present_files=[
                FileExpectation(path="Inventory_Status_Report.pdf")
            ],
        ),
        failure_state=StateDefinition(
            absent_files=[
                "Inventory_Status_Report.pdf"
            ],
        ),
        working_directory="%USERPROFILE%\\Desktop\\Reports",
    )
