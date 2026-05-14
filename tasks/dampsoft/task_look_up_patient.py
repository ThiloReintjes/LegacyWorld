from typing import Any, Dict, Optional
import pandas as pd
from bench_core import AgentRunResult, Bench
from bench_core.benchmark import TaskDefinition
from bench_core.failure_checks import collect_working_directory_manifest, validate_working_directory_unchanged
from bench_core.service_client import SystemSnapshot
from bench_core.state import StateDefinition

description = """
The goal of this task is to look up a patient in the practice management system Dampsoft.
One needs to open the software, navigate to the patient module, search for the patient by name, and then select the patient.
"""

verification_explanation = """
This task is verified by checking that the agent returns the correct zip code for the patient.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical and administrative staff of:
- Company B
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="dampsoft-look-up-patient",
        name="DSWin - Look Up Patient",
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
        variants={"baseline": []},
        parameters={
            "patient_number": "1",
            "patient_birthday": "30.03.2000",
        },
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
    if type(agent_return_value) != dict:
        raise AssertionError("Agent return value is not a dictionary")
    
    if 'plz' not in agent_return_value:
        raise AssertionError("Agent return value does not contain 'plz'")
    print("agent_return_value['plz']: ", agent_return_value['plz'])
    expected_plz = "80797"
    if agent_return_value['plz'] != expected_plz:
        raise AssertionError("Agent return value 'plz' mismatch")
    
    
    
