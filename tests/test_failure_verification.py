from __future__ import annotations

import sys
import unittest
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_core.agents import AgentRunResult, AgentRunStatus
from bench_core.benchmark import Bench, TaskDefinition, TaskRunStatus
from bench_core.dbf_utils import delta_has_changes
from bench_core.failure_checks import assert_manifest_unchanged
from bench_core.service_client import FileEntry, SystemSnapshot
from bench_core.task_registry import TaskRegistry


def make_snapshot(
    *,
    files: list[FileEntry] | None = None,
    files_truncated: bool = False,
    working_directory: str = "C:\\test",
) -> SystemSnapshot:
    return SystemSnapshot(
        captured_at_utc=datetime.min,
        machine_name="test-machine",
        working_directory=working_directory,
        files=files or [],
        files_truncated=files_truncated,
        open_windows=[],
        open_windows_error=None,
    )


def make_file(relative_path: str, *, length: int = 1, sha256_hex: str | None = "abc") -> FileEntry:
    return FileEntry(
        relative_path=relative_path,
        length=length,
        last_write_time_utc=datetime.min,
        sha256_hex=sha256_hex,
        notes=None,
    )


class FakeSvc:
    def __init__(self, snapshots: list[SystemSnapshot]) -> None:
        self._snapshots = list(snapshots)
        self.set_working_directory_calls: list[str] = []

    def snapshot_state(self) -> SystemSnapshot:
        if not self._snapshots:
            raise AssertionError("No snapshot queued")
        return self._snapshots.pop(0)

    def set_working_directory(self, working_directory: str):
        self.set_working_directory_calls.append(working_directory)
        return {"workingDirectory": working_directory}


class FakeAgentHandler:
    def __init__(self, result: AgentRunResult) -> None:
        self._result = result

    def run_task(self, _task: TaskDefinition) -> AgentRunResult:
        return self._result


@dataclass
class SpyState:
    name: str
    fail: bool = False
    labels: list[str] | None = None

    def __post_init__(self) -> None:
        if self.labels is None:
            self.labels = []

    def verify(self, _snapshot: SystemSnapshot, label: str) -> None:
        self.labels.append(label)
        if self.fail:
            raise AssertionError(f"{self.name} failed")


class BenchFailureVerificationTests(unittest.TestCase):
    def test_success_path_uses_goal_state_and_after_run(self) -> None:
        initial_state = SpyState("initial")
        goal_state = SpyState("goal")
        failure_state = SpyState("failure")
        calls: list[str] = []

        def after_run(*_args) -> None:
            calls.append("after_run")

        def after_failure(*_args) -> None:
            calls.append("after_failure")

        task = TaskDefinition(
            id="success-task",
            name="Success Task",
            software="Test",
            is_legacy=False,
            description="",
            verification_explanation="",
            verified_by="",
            initial_state=initial_state,  # type: ignore[arg-type]
            goal_state=goal_state,  # type: ignore[arg-type]
            failure_state=failure_state,  # type: ignore[arg-type]
            after_run=after_run,
            after_failure=after_failure,
        )
        agent_result = AgentRunResult(
            job_id="1",
            created_at=None,
            completed_at=None,
            duration_seconds=None,
            status=AgentRunStatus.SUCCESS,
            total_input_tokens=None,
            total_output_tokens=None,
            cost=None,
            data={},
        )

        bench = Bench(FakeSvc([make_snapshot(), make_snapshot()]))
        outcome = bench.bench_task(task, agent_handler=FakeAgentHandler(agent_result))

        self.assertEqual(outcome.status, TaskRunStatus.AGENT_SUCCESS_STATE_VALID)
        self.assertEqual(initial_state.labels, ["success-task initial state"])
        self.assertEqual(goal_state.labels, ["success-task goal state"])
        self.assertEqual(failure_state.labels, [])
        self.assertEqual(calls, ["after_run"])

    def test_failure_path_uses_failure_state_and_after_failure(self) -> None:
        initial_state = SpyState("initial")
        goal_state = SpyState("goal")
        failure_state = SpyState("failure")
        captured_context = {"marker": "ctx"}
        seen_contexts: list[dict[str, str]] = []

        def before_run(*_args):
            return captured_context

        def after_failure(_bench, _before_snapshot, _after_snapshot, _agent_result, _task, context) -> None:
            seen_contexts.append(context)

        task = TaskDefinition(
            id="failure-task",
            name="Failure Task",
            software="Test",
            is_legacy=False,
            description="",
            verification_explanation="",
            verified_by="",
            initial_state=initial_state,  # type: ignore[arg-type]
            goal_state=goal_state,  # type: ignore[arg-type]
            failure_state=failure_state,  # type: ignore[arg-type]
            before_run=before_run,
            after_failure=after_failure,
        )
        agent_result = AgentRunResult(
            job_id="2",
            created_at=None,
            completed_at=None,
            duration_seconds=None,
            status=AgentRunStatus.FAILURE,
            total_input_tokens=None,
            total_output_tokens=None,
            cost=None,
            data={},
        )

        bench = Bench(FakeSvc([make_snapshot(), make_snapshot()]))
        outcome = bench.bench_task(task, agent_handler=FakeAgentHandler(agent_result))

        self.assertEqual(outcome.status, TaskRunStatus.AGENT_FAILURE_STATE_VALID)
        self.assertEqual(initial_state.labels, ["failure-task initial state"])
        self.assertEqual(goal_state.labels, [])
        self.assertEqual(failure_state.labels, ["failure-task failure state"])
        self.assertEqual(seen_contexts, [captured_context])

    def test_failure_path_falls_back_to_initial_state_when_failure_state_missing(self) -> None:
        initial_state = SpyState("initial")
        goal_state = SpyState("goal")
        task = TaskDefinition(
            id="fallback-task",
            name="Fallback Task",
            software="Test",
            is_legacy=False,
            description="",
            verification_explanation="",
            verified_by="",
            initial_state=initial_state,  # type: ignore[arg-type]
            goal_state=goal_state,  # type: ignore[arg-type]
        )
        agent_result = AgentRunResult(
            job_id="3",
            created_at=None,
            completed_at=None,
            duration_seconds=None,
            status=AgentRunStatus.FAILURE,
            total_input_tokens=None,
            total_output_tokens=None,
            cost=None,
            data={},
        )

        bench = Bench(FakeSvc([make_snapshot(), make_snapshot()]))
        outcome = bench.bench_task(task, agent_handler=FakeAgentHandler(agent_result))

        self.assertEqual(outcome.status, TaskRunStatus.AGENT_FAILURE_STATE_VALID)
        self.assertEqual(
            initial_state.labels,
            ["fallback-task initial state", "fallback-task initial state"],
        )
        self.assertEqual(goal_state.labels, [])

    def test_failure_path_invalid_status_when_failure_state_check_fails(self) -> None:
        task = TaskDefinition(
            id="invalid-task",
            name="Invalid Task",
            software="Test",
            is_legacy=False,
            description="",
            verification_explanation="",
            verified_by="",
            initial_state=SpyState("initial"),  # type: ignore[arg-type]
            goal_state=SpyState("goal"),  # type: ignore[arg-type]
            failure_state=SpyState("failure", fail=True),  # type: ignore[arg-type]
        )
        agent_result = AgentRunResult(
            job_id="4",
            created_at=None,
            completed_at=None,
            duration_seconds=None,
            status=AgentRunStatus.FAILURE,
            total_input_tokens=None,
            total_output_tokens=None,
            cost=None,
            data={},
        )

        bench = Bench(FakeSvc([make_snapshot(), make_snapshot()]))
        outcome = bench.bench_task(task, agent_handler=FakeAgentHandler(agent_result))

        self.assertEqual(outcome.status, TaskRunStatus.AGENT_FAILURE_STATE_INVALID)
        self.assertEqual(outcome.message, "failure failed")


class FailureCheckHelperTests(unittest.TestCase):
    def test_manifest_helper_fails_closed_when_snapshots_are_truncated(self) -> None:
        after_snapshot = make_snapshot(
            files=[make_file("example.txt")],
            files_truncated=True,
        )
        with self.assertRaisesRegex(AssertionError, "final snapshot files were truncated"):
            assert_manifest_unchanged(
                {"example.txt": (1, "abc")},
                after_snapshot,
                before_truncated=False,
                label="manifest check",
            )

    def test_delta_has_changes_handles_modified_list(self) -> None:
        self.assertFalse(
            delta_has_changes(
                {
                    "added": pd.DataFrame(),
                    "removed": pd.DataFrame(),
                    "modified": [],
                }
            )
        )
        self.assertTrue(
            delta_has_changes(
                {
                    "added": pd.DataFrame(),
                    "removed": pd.DataFrame(),
                    "modified": [{"key": (1,)}],
                }
            )
        )


class TaskFactorySmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = TaskRegistry(Path(__file__).resolve().parents[1] / "tasks")

    def test_file_creation_task_has_failure_state(self) -> None:
        task = self.registry.get_task_by_id("notepad-1")
        self.assertIsNotNone(task.failure_state)
        self.assertIn("note.txt", task.failure_state.absent_files)

    def test_dbf_task_has_after_failure(self) -> None:
        task = self.registry.get_task_by_id("dampsoft-add-patient-doc")
        self.assertTrue(callable(task.after_failure))

    def test_directory_manifest_task_has_before_and_after_failure(self) -> None:
        task = self.registry.get_task_by_id("open-vs-code")
        self.assertTrue(callable(task.before_run))
        self.assertTrue(callable(task.after_failure))

    def test_best_effort_task_uses_fallback_behavior(self) -> None:
        task = self.registry.get_task_by_id("add-two-numbers")
        self.assertIsNone(task.failure_state)
        self.assertIsNone(task.after_failure)


if __name__ == "__main__":
    unittest.main()
