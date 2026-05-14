from ast import Dict
from typing import Optional
from bench_core import Bench
from bench_core.benchmark import TaskDefinition
from bench_core.state import StateDefinition
from bench_core.service_client import SystemSnapshot
from bench_core.agents import AgentRunResult

description = """
The goal of this task is to add an operation report to the practice management system Open Clinic.
One needs to open the software, navigate to the operation module, select the patient, select the operation, fill in the operation details, and then save the operation report.
"""

verification_explanation = """
This task is verified by checking that the agent returns the correct time slot for the operation report, which is a value that is not known in advance, and is discovered in the run.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical, nursing and administrative staff of:
- Company C
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="open-clinic-add-operation-report",
        name="Open Clinic - Add Operation Report",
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
    print("agent_result: ", agent_result.data.get("result"))
    expected_field = "time_slot"
    value_to_check = "08:00-09:00"
    
    # check if result is a dict
    if type(agent_result.data.get("result")) != dict:
        raise AssertionError("Agent return value is not a dictionary")
    if expected_field not in agent_result.data.get("result"):
        raise AssertionError("Agent return value does not contain 'record_number'")
    if agent_result.data.get("result")[expected_field] != value_to_check:
        raise AssertionError("Agent return value is not " + value_to_check)
    print("Agent return value is " + value_to_check)
