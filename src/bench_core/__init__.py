"""Core helpers for running desktop benchmarks."""

from .agents import AgentHandler, AgentRunResult, LegacyUseAgentHandler
from .benchmark import Bench, TaskDefinition, TaskRunStatus
from .events import (
    EventAction,
    EventDefinition,
    ExecuteCommandAction,
    TerminateProcessAction,
    TriggerDialogAction,
)
from .failure_checks import (
    assert_manifest_unchanged,
    build_file_manifest,
    collect_working_directory_manifest,
    validate_working_directory_unchanged,
)
from .reporting import save_report
from .service_client import BenchSvcClient, CommandResult, CommandSpec
from .state import StateDefinition, FileExpectation, WindowExpectation
from .vm import VM

__all__ = [
    "Bench",
    "TaskDefinition",
    "TaskRunStatus",
    "CommandSpec",
    "StateDefinition",
    "FileExpectation",
    "WindowExpectation",
    "BenchSvcClient",
    "CommandResult",
    "save_report",
    "AgentHandler",
    "AgentRunResult",
    "LegacyUseAgentHandler",
    "EventDefinition",
    "EventAction",
    "TerminateProcessAction",
    "ExecuteCommandAction",
    "TriggerDialogAction",
    "VM",
    "assert_manifest_unchanged",
    "build_file_manifest",
    "collect_working_directory_manifest",
    "validate_working_directory_unchanged",
]
