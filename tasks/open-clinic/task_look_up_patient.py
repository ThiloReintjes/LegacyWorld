
from ast import Dict
from typing import Optional
from bench_core import Bench
from bench_core.benchmark import TaskDefinition
from bench_core.failure_checks import collect_working_directory_manifest, validate_working_directory_unchanged
from bench_core.state import StateDefinition
from bench_core.service_client import SystemSnapshot
from bench_core.agents import AgentRunResult

description = """
The goal of this task is to look up a patient in the practice management system Open Clinic.
One needs to open the software, navigate to the patient module, search for the patient by name, and then select the patient.
"""

verification_explanation = """
This task is verified by checking that the agent returns the correct record number for the patient, which is a value that is not known in advance, and is discovered in the run.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical, nursing and administrative staff of:
- Company C
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="open-clinic-look-up-patient",
        name="Open Clinic - Look Up Patient",
        software="Open Clinic",
        is_legacy=False,
        generated_prompt_available=True,
        description=description,
        verification_explanation=verification_explanation,
        verified_by=verified_by,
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
        after_run=check_agent_output,
        after_failure=validate_working_directory_unchanged,
    )


def check_agent_output(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    _context: Dict | None,
) -> None:
    # make sure that the record number is 9969
    print("agent_result: ", agent_result.data.get("result"))
    
    # check if result is a dict
    if type(agent_result.data.get("result")) != dict:
        raise AssertionError("Agent return value is not a dictionary")
    if 'record_number' not in agent_result.data.get("result"):
        raise AssertionError("Agent return value does not contain 'record_number'")
    if agent_result.data.get("result")['record_number'] != "9969":
        raise AssertionError("Agent return value is not 9969")
    print("Agent return value is 9969")
