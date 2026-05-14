from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, List

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .service_client import BenchSvcClient, CommandSpec


logger = logging.getLogger(__name__)


class EventAction(ABC):
    """Base class for event actions."""

    @abstractmethod
    def execute(self, bench_svc: "BenchSvcClient") -> None:
        """Execute the action via the BenchSvc client."""
        pass

    @abstractmethod
    def to_dict(self) -> Dict[str, Any]:
        """Convert action to dictionary for serialization."""
        pass


@dataclass
class TerminateProcessAction(EventAction):
    """Action to terminate a process by name."""

    process_name: str

    def execute(self, bench_svc: "BenchSvcClient") -> None:
        logger.info("Executing TerminateProcessAction for process '%s'", self.process_name)
        result = bench_svc.execute_event(
            event_type="terminate_process",
            parameters={"processName": self.process_name}
        )
        if not result.get("success"):
            raise RuntimeError(f"Failed to terminate process '{self.process_name}': {result.get('message')}")
        logger.info("Successfully terminated process '%s'", self.process_name)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": "terminate_process",
            "process_name": self.process_name,
        }


@dataclass
class ExecuteCommandAction(EventAction):
    """Action to execute a command."""

    command: "CommandSpec"

    def execute(self, bench_svc: "BenchSvcClient") -> None:
        logger.info("Executing ExecuteCommandAction: %s", self.command.command_path)
        result = bench_svc.execute_event(
            event_type="execute_command",
            parameters={
                "commandPath": self.command.command_path,
                "arguments": self.command.arguments,
                "workingDirectory": self.command.working_directory,
                "waitForExit": self.command.wait_for_exit,
                "timeoutSeconds": self.command.timeout_seconds,
            }
        )
        if not result.get("success"):
            raise RuntimeError(f"Failed to execute command '{self.command.command_path}': {result.get('message')}")
        logger.info("Successfully executed command '%s'", self.command.command_path)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": "execute_command",
            "command": self.command.to_payload(),
        }


@dataclass
class TriggerDialogAction(EventAction):
    """Action to trigger a Windows dialog."""

    dialog_type: str
    params: Dict[str, Any]

    def execute(self, bench_svc: "BenchSvcClient") -> None:
        logger.info("Executing TriggerDialogAction: %s", self.dialog_type)
        result = bench_svc.execute_event(
            event_type="trigger_dialog",
            parameters={
                "dialogType": self.dialog_type,
                **self.params
            }
        )
        if not result.get("success"):
            raise RuntimeError(f"Failed to trigger dialog '{self.dialog_type}': {result.get('message')}")
        logger.info("Successfully triggered dialog '%s'", self.dialog_type)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": "trigger_dialog",
            "dialog_type": self.dialog_type,
            "params": self.params,
        }


@dataclass
class EventDefinition:
    """Definition of a time-based event."""

    delay_seconds: float
    action: EventAction

    def to_dict(self) -> Dict[str, Any]:
        return {
            "delay_seconds": self.delay_seconds,
            "action": self.action.to_dict(),
        }


class EventDispatcher:
    """Manages event execution in a background thread."""

    def __init__(self, events: List[EventDefinition], bench_svc: "BenchSvcClient") -> None:
        self._events = sorted(events, key=lambda e: e.delay_seconds)
        self._bench_svc = bench_svc
        self._start_time: float | None = None
        self._stop_flag = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None
        self._check_interval = 0.1  # Check every 100ms

    def start(self) -> None:
        """Start the event dispatcher in a background thread."""
        if self._thread is not None:
            raise RuntimeError("EventDispatcher already started")

        self._start_time = time.time()
        self._stop_flag.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        logger.info("EventDispatcher started with %d event(s)", len(self._events))

    def stop(self) -> None:
        """Stop the event dispatcher and wait for the thread to finish."""
        if self._thread is None:
            return

        logger.info("Stopping EventDispatcher")
        self._stop_flag.set()
        self._thread.join(timeout=5.0)
        self._thread = None

        # Re-raise any error that occurred in the background thread
        if self._error is not None:
            raise self._error

    def _run(self) -> None:
        """Background thread main loop."""
        try:
            self._check_and_fire()
        except Exception as exc:
            logger.exception("EventDispatcher encountered an error")
            self._error = exc
            # Stop flag will be set when stop() is called

    def _check_and_fire(self) -> None:
        """Check for events that should fire and execute them."""
        if self._start_time is None:
            raise RuntimeError("EventDispatcher not started")

        fired_indices = []

        while not self._stop_flag.is_set():
            if not self._events:
                # All events have been fired
                break

            elapsed = time.time() - self._start_time
            
            # Check each event to see if it should fire
            for idx, event in enumerate(self._events):
                if idx in fired_indices:
                    continue

                if elapsed >= event.delay_seconds:
                    logger.info(
                        "Firing event at %.2fs (scheduled for %.2fs): %s",
                        elapsed,
                        event.delay_seconds,
                        type(event.action).__name__
                    )
                    event.action.execute(self._bench_svc)
                    fired_indices.append(idx)

            # Remove fired events
            if fired_indices:
                self._events = [e for idx, e in enumerate(self._events) if idx not in fired_indices]
                fired_indices = []

            # Sleep briefly before next check
            self._stop_flag.wait(self._check_interval)