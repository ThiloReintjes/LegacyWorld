

from typing import Optional
from ast import Dict
from bench_core import Bench
from bench_core.benchmark import TaskDefinition
from bench_core.state import FileExpectation, StateDefinition
from bench_core.service_client import SystemSnapshot
from bench_core.agents import AgentRunResult

description = """
The goal of this task is to open the practice management system Open Clinic.
One needs to find the correct shortcut icon on the desktop and double click on it to open the software, and then wait for the software to load.
"""

verification_explanation = """
This task is verified by checking that the agent returns the correct url for the open clinic, which is the home page of the software.
This url is not known in advance, and is discovered in the run.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical, nursing and administrative staff of:
- Company C
"""

def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="open-clinic-open-application",
        name="Open Clinic - Open Application",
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
    # make sure that the url is the home page of the open clinic
    print("agent_result: ", agent_result.data.get("result"))
    value_to_check = "localhost:10088"

    # check if result is a dict
    if type(agent_result.data.get("result")) != dict:
        raise AssertionError("Agent return value is not a dictionary")
    if 'url' not in agent_result.data.get("result"):
        raise AssertionError("Agent return value does not contain 'url'")
    if value_to_check not in agent_result.data.get("result")['url'].lower().replace("http://", "").replace("/", ""):
        raise AssertionError("Agent return value does not contain the value to check")
    
    print("Agent return value is the home page of the open clinic")
