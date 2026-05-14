
from bench_core.benchmark import Bench, TaskDefinition
from bench_core.agents import AgentRunResult
from bench_core.failure_checks import collect_working_directory_manifest, validate_working_directory_unchanged
from bench_core.service_client import SystemSnapshot
from typing import Dict, Optional
from bench_core.state import StateDefinition
import pandas as pd

description = """
The goal of this task is to load a report into Crystal Reports Viewer 2016.
One needs to open the software, load the correct report by navigating through windows explorer.
"""

verification_explanation = """
This task is verified by having the agent return the title of the report and checking if it is correct.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by administrative staff of:
- Company A
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="crystal-reports-viewer-load-report",
        name="Crystal - Load Report",
        software="Crystal Reports Viewer 2016",
        description=description,
        is_legacy=True,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
        generated_prompt_available=True,
        initial_state=StateDefinition(
        ),
        goal_state=StateDefinition(
        ),
        working_directory="%USERPROFILE%\\Desktop\\Reports",
        before_run=collect_working_directory_manifest,
        after_run=validate_return_value,
        after_failure=validate_working_directory_unchanged,
    )

def validate_return_value(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    _context: Dict[str, pd.DataFrame] | None,
) -> None:
    
    agent_return_value = agent_result.data.get("result")
    print("agent_return_value: ", agent_return_value)
    if 'title' not in agent_return_value:
        raise AssertionError("Agent return value does not contain 'title'")
    expected_title = "Inventory_Status_Report.rpt - SAP Crystal Reports 2016 viewer"
    if agent_return_value['title'] != expected_title:
        raise AssertionError("Agent return value 'title' mismatch")
