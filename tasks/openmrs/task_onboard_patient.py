from typing import Optional
from ast import Dict
from bench_core import Bench
from bench_core.benchmark import TaskDefinition
from bench_core.state import StateDefinition
from bench_core.service_client import SystemSnapshot
from bench_core.agents import AgentRunResult

description = """
The goal of this task is to onboard a new patient to the practice management system OpenMRS.
One needs to open the software, navigate to the patient module, fill in the patient details, and save the patient.
"""

verification_explanation = """
The patient's calculated system data.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical, nursing and administrative staff of:
- Company C
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="openmrs-onboard-patient",
        name="OpenMRS - Onboard Patient",
        software="OpenMRS",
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
        after_run=check_agent_output,
    )


def check_agent_output(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    _context: Dict | None,
) -> None:
    # make sure that the record number is the one we expect
    print("agent_result: ", agent_result.data.get("result"))
    expected_field = "age"
    value_to_check = "26"
    
    # check if result is a dict
    if type(agent_result.data.get("result")) != dict:
        raise AssertionError("Agent return value is not a dictionary")
    if expected_field not in agent_result.data.get("result"):
        raise AssertionError("Agent return value does not contain '" + expected_field + "'")
    if agent_result.data.get("result")[expected_field] != value_to_check:
        raise AssertionError("Agent return value '" + expected_field + "' is not " + value_to_check)
    print("Agent return value '" + expected_field + "' is " + value_to_check)
