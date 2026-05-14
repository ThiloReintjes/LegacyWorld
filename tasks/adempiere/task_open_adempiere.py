from ast import Dict
from typing import Optional
from bench_core import Bench
from bench_core.benchmark import TaskDefinition
from bench_core.state import StateDefinition
from bench_core.service_client import SystemSnapshot
from bench_core.agents import AgentRunResult


from bench_core.benchmark import TaskDefinition
from bench_core.state import FileExpectation, StateDefinition

description = """
A simple task, to open Adempiere web-ui via a bash script that starts the required background servies, and opens up the web-ui login page in the browser.
"""

verification_explanation = """
Name of the preselected user id is returned. (GardnerUser)
Since this task does not alter any persistent data, we verify by having the agent return a user id that is not known, and has to be discovered in the run.
"""

verified_by = """
This task is a sub task of tasks that were created in collaboration with, and verified as a real-world task by administrative staff of:
- Company A
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="adempiere-open-adempiere",
        name="Adempiere - Open Adempiere",
        software="Adempiere",
        is_legacy=True,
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
    expected_field = "url"
    value_to_check = "localhost:8080/webui/"
    
    # check if result is a dict
    if type(agent_result.data.get("result")) != dict:
        raise AssertionError("Agent return value is not a dictionary")
    if expected_field not in agent_result.data.get("result"):
        raise AssertionError("Agent return value does not contain 'record_number'")
    result_value = agent_result.data.get("result")[expected_field]
    # normalization of both
    result_value = result_value.lower().replace("http://", "").replace("/", "")
    value_to_check = value_to_check.lower().replace("http://", "").replace("/", "")
    if result_value != value_to_check:
        raise AssertionError("Agent return value is not " + value_to_check)
    print("Agent return value is " + value_to_check)
