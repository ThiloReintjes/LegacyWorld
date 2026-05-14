from typing import Dict
import random
from typing import Optional

from bench_core.agents import AgentRunResult, AgentRunStatus
from bench_core.benchmark import Bench, TaskDefinition
from bench_core.service_client import SystemSnapshot
from bench_core.state import StateDefinition

description = """
The goal of this task is to add two numbers together, using a calculator.
One needs to open the calculator, enter the first number, enter the second number, and then click the add button.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by checking that the result, returned by the agent, is correct.
"""

verified_by = """
"""


def create_task() -> TaskDefinition:
    # Randomly choose two integers between 1 and 9 inclusive
    number_a = random.randint(1, 9)
    number_b = random.randint(1, 9)

    return TaskDefinition(
        id="add-two-numbers",
        name="Calculator - Add two numbers",
        software="Calculator",
        is_legacy=False,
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
        variants={"baseline": []},
        parameters={
            "number_a": str(number_a),
            "number_b": str(number_b),
        },
        after_run=validate_add_two_numbers,
    )

def validate_add_two_numbers(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict | None,
) -> None:
    if agent_result.status == AgentRunStatus.FAILURE:
        # couldn't complete the task, so we can't validate the result
        return

    number_a = int(task.parameters["number_a"])
    number_b = int(task.parameters["number_b"])
    sum = number_a + number_b
    print("Agent result:")
    print(agent_result)
    agent_sum = int(agent_result.data["result"]['sum'])
    if sum != agent_sum:
        raise AssertionError(f"Result is not correct: {sum} != {agent_sum}")