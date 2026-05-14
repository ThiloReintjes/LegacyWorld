from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

import requests

from .agents import AgentHandler, AgentRunResult, AgentRunStatus
from .service_client import BenchSvcClient, SystemSnapshot
from .state import StateDefinition

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .events import EventDefinition, EventDispatcher


logger = logging.getLogger(__name__)


@dataclass
class TaskDefinition:
    id: str
    name: str
    software: str
    is_legacy: bool
    description: str
    verification_explanation: str
    verified_by: str
    initial_state: StateDefinition
    goal_state: StateDefinition
    failure_state: Optional[StateDefinition] = None
    generated_prompt_available: bool = False
    working_directory: Optional[str] = None
    variants: Dict[str, List["EventDefinition"]] = field(default_factory=dict)
    events: List["EventDefinition"] = field(default_factory=list)
    parameters: Dict[str, Any] = field(default_factory=dict)
    before_run: Optional[Callable[["Bench", SystemSnapshot, "TaskDefinition"], Any]] = None
    after_run: Optional[
        Callable[["Bench", SystemSnapshot, SystemSnapshot, Optional[AgentRunResult], "TaskDefinition", Any], None]
    ] = None
    after_failure: Optional[
        Callable[["Bench", SystemSnapshot, SystemSnapshot, Optional[AgentRunResult], "TaskDefinition", Any], None]
    ] = None

    def __post_init__(self) -> None:
        # If explicit events were provided and no variants were specified, map them to baseline
        if self.events:
            if self.variants:
                raise ValueError("Cannot specify both events and variants for a task definition")
            self.variants = {"baseline": list(self.events)}
        else:
            normalized: Dict[str, List["EventDefinition"]] = {}
            for name, variant_events in self.variants.items():
                normalized[name] = list(variant_events or [])
            self.variants = normalized

        if not self.variants:
            self.variants = {"baseline": []}

        default_variant = self.default_variant_name()
        # Maintain backwards compatibility with legacy callers accessing task.events
        self.events = self.variants[default_variant]

    def variant_names(self) -> List[str]:
        return sorted(self.variants.keys())

    def default_variant_name(self) -> str:
        if "baseline" in self.variants:
            return "baseline"
        return self.variant_names()[0]

    def resolve_variant_name(self, variant_name: Optional[str]) -> str:
        if variant_name is None:
            return self.default_variant_name()
        if variant_name not in self.variants:
            raise KeyError(f"Variant '{variant_name}' is not defined for task {self.id}")
        return variant_name

    def get_events_for_variant(self, variant_name: str) -> List["EventDefinition"]:
        try:
            return self.variants[variant_name]
        except KeyError as exc:  # pragma: no cover - defensive
            raise KeyError(f"Variant '{variant_name}' is not defined for task {self.id}") from exc


class TaskRunStatus(StrEnum):
    AGENT_SUCCESS_STATE_VALID = "agent_success_state_valid"
    AGENT_SUCCESS_STATE_INVALID = "agent_success_state_invalid"
    AGENT_FAILURE_STATE_VALID = "agent_failure_state_valid"
    AGENT_FAILURE_STATE_INVALID = "agent_failure_state_invalid"


@dataclass
class TaskRunOutcome:
    task_id: str
    status: TaskRunStatus
    message: str
    agent_result: Optional[AgentRunResult]
    initial_snapshot: SystemSnapshot
    final_snapshot: Optional[SystemSnapshot]
    variant_name: Optional[str] = None


def _agent_run_succeeded(agent_result: Optional[AgentRunResult]) -> bool:
    """Returns True if agent succeeded or didn't run (None/no status = success)."""
    return agent_result is None or agent_result.status is None or agent_result.status == AgentRunStatus.SUCCESS


def _compose_status(
    *,
    state_valid: bool,
    agent_result: Optional[AgentRunResult],
    agent_success_override: Optional[bool] = None,
) -> TaskRunStatus:
    """Compose task status from state validity and agent success."""
    agent_success = agent_success_override if agent_success_override is not None else _agent_run_succeeded(agent_result)

    if agent_success and state_valid:
        return TaskRunStatus.AGENT_SUCCESS_STATE_VALID
    if agent_success and not state_valid:
        return TaskRunStatus.AGENT_SUCCESS_STATE_INVALID
    if not agent_success and state_valid:
        return TaskRunStatus.AGENT_FAILURE_STATE_VALID
    return TaskRunStatus.AGENT_FAILURE_STATE_INVALID


class Bench:
    def __init__(self, bench_svc: BenchSvcClient) -> None:
        self._svc = bench_svc

    def bench_task(
        self,
        task: TaskDefinition,
        *,
        variant_name: Optional[str] = None,
        agent_handler: Optional[AgentHandler] = None,
    ) -> TaskRunOutcome:
        # No need to prepare since we are using a differencing image (for now at least)
        # prepare_result = self._svc.prepare()
        # if prepare_result.get("status") != "prepared":
        #     raise RuntimeError(f"BenchSvc prepare failed: {prepare_result}")

        resolved_variant = task.resolve_variant_name(variant_name)
        current_events = task.get_events_for_variant(resolved_variant)
        task.events = current_events

        if task.working_directory is not None:
            logger.info("Setting working directory to '%s' for task %s", task.working_directory, task.id)
            self._svc.set_working_directory(task.working_directory)

        logger.info(
            "Starting bench task '%s' (%s) variant '%s'",
            task.name,
            task.id,
            resolved_variant,
        )
        initial_snapshot = self._svc.snapshot_state()
        try:
            task.initial_state.verify(initial_snapshot, label=f"{task.id} initial state")
        except AssertionError as exc:
            logger.warning("Task %s failed initial state verification: %s", task.id, exc)
            return TaskRunOutcome(
                task_id=task.id,
                variant_name=resolved_variant,
                status=_compose_status(
                    state_valid=False,
                    agent_result=None,
                    agent_success_override=False,
                ),
                message=str(exc),
                agent_result=None,
                initial_snapshot=initial_snapshot,
                final_snapshot=None,
            )

        before_context: Any = None
        if task.before_run is not None:
            try:
                before_context = task.before_run(self, initial_snapshot, task)
            except AssertionError as exc:
                logger.warning("Task %s before_run hook failed: %s", task.id, exc)
                return TaskRunOutcome(
                    task_id=task.id,
                    variant_name=resolved_variant,
                    status=_compose_status(
                        state_valid=False,
                        agent_result=None,
                        agent_success_override=False,
                    ),
                    message=str(exc),
                    agent_result=None,
                    initial_snapshot=initial_snapshot,
                    final_snapshot=None,
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception("Task %s before_run hook raised an exception", task.id)
                return TaskRunOutcome(
                    task_id=task.id,
                    variant_name=resolved_variant,
                    status=_compose_status(
                        state_valid=False,
                        agent_result=None,
                        agent_success_override=False,
                    ),
                    message=f"before_run hook failed: {exc}",
                    agent_result=None,
                    initial_snapshot=initial_snapshot,
                    final_snapshot=None,
                )

        # Start event dispatcher if task has events
        dispatcher: Optional["EventDispatcher"] = None
        if current_events:
            from .events import EventDispatcher
            dispatcher = EventDispatcher(current_events, self._svc)
            dispatcher.start()
            logger.info("Started EventDispatcher with %d event(s)", len(current_events))

        agent_result: Optional[AgentRunResult] = None
        try:
            if agent_handler is not None:
                try:
                    logger.info("Running agent handler %s for task %s", type(agent_handler).__name__, task.id)
                    agent_result = agent_handler.run_task(task)
                    logger.info(
                        "Agent handler completed for task %s with status %s",
                        task.id,
                        agent_result.status,
                    )
                except Exception as exc:  # pragma: no cover - external dependency
                    logger.exception("Agent handler raised an exception for task %s", task.id)
                    return TaskRunOutcome(
                        task_id=task.id,
                        variant_name=resolved_variant,
                        status=_compose_status(
                            state_valid=False,
                            agent_result=None,
                            agent_success_override=False,
                        ),
                        message=str(exc),
                        agent_result=None,
                        initial_snapshot=initial_snapshot,
                        final_snapshot=None,
                    )
        finally:
            # Stop event dispatcher
            if dispatcher is not None:
                try:
                    dispatcher.stop()
                    logger.info("EventDispatcher stopped successfully")
                except Exception as exc:
                    logger.exception("EventDispatcher raised an exception for task %s", task.id)
                    return TaskRunOutcome(
                        task_id=task.id,
                        variant_name=resolved_variant,
                        status=_compose_status(
                            state_valid=False,
                            agent_result=agent_result,
                        ),
                        message=f"Event execution failed: {exc}",
                        agent_result=agent_result,
                        initial_snapshot=initial_snapshot,
                        final_snapshot=None,
                    )

        # Restore working directory before final snapshot (agent may have changed it)
        if task.working_directory is not None:
            try:
                self._svc.set_working_directory(task.working_directory)
            except (requests.exceptions.RequestException, requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
                logger.warning("Failed to restore working directory before final snapshot: %s", exc)

        # Capture final snapshot - handle case where VM service may be unavailable
        final_snapshot: Optional[SystemSnapshot] = None
        try:
            final_snapshot = self._svc.snapshot_state()
            logger.info("Final snapshot: %s", final_snapshot)
        except (requests.exceptions.RequestException, requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            logger.error(
                "Failed to capture final snapshot for task %s (VM service may be unavailable): %s",
                task.id,
                exc,
            )
            # Return early with failure status since we can't verify state without snapshot
            return TaskRunOutcome(
                task_id=task.id,
                variant_name=resolved_variant,
                status=_compose_status(
                    state_valid=False,
                    agent_result=agent_result,
                ),
                message=f"Failed to capture final snapshot: {exc}",
                agent_result=agent_result,
                initial_snapshot=initial_snapshot,
                final_snapshot=None,
            )

        agent_succeeded = _agent_run_succeeded(agent_result)
        state_definition = task.goal_state if agent_succeeded else (task.failure_state or task.initial_state)
        if agent_succeeded:
            state_label = "goal state"
        else:
            state_label = "failure state" if task.failure_state is not None else "initial state"

        state_valid = False
        try:
            state_definition.verify(final_snapshot, label=f"{task.id} {state_label}")
            message = "Task state was valid"
            logger.info("Task %s %s was valid", task.id, state_label)
            state_valid = True
        except AssertionError as exc:
            message = str(exc)
            logger.warning("Task %s %s was invalid: %s", task.id, state_label, exc)

        validation_hook = task.after_run if agent_succeeded else task.after_failure
        hook_label = "after_run" if agent_succeeded else "after_failure"

        if state_valid and validation_hook is not None:
            try:
                validation_hook(self, initial_snapshot, final_snapshot, agent_result, task, before_context)
                logger.info("Task %s %s hook completed", task.id, hook_label)
            except AssertionError as exc:
                message = str(exc)
                state_valid = False
                logger.warning("Task %s failed %s verification: %s", task.id, hook_label, exc)
            except Exception as exc:  # pragma: no cover - defensive
                message = f"{hook_label} hook failed: {exc}"
                state_valid = False
                logger.exception("Task %s %s hook raised an exception", task.id, hook_label)

        return TaskRunOutcome(
            task_id=task.id,
            status=_compose_status(
                state_valid=state_valid,
                agent_result=agent_result,
            ),
            message=message,
            agent_result=agent_result,
            initial_snapshot=initial_snapshot,
            final_snapshot=final_snapshot,
        )
