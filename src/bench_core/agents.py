from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, TYPE_CHECKING

import requests
import socket

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .benchmark import TaskDefinition


logger = logging.getLogger(__name__)


MODE_CUSTOM = "custom"
MODE_GENERATED_PROMPT = "generated-prompt"
GEN_API_PREFIX = "gen-"


@contextmanager
def _ipv4_only():
    """Temporarily force urllib3/requests to resolve hostnames via IPv4 only."""

    try:
        from urllib3.util import connection  # type: ignore
    except ImportError:  # pragma: no cover - fallback if urllib3 layout changes
        yield
        return

    try:
        original = connection.allowed_gai_family
    except AttributeError:  # pragma: no cover - unexpected urllib3 variant
        yield
        return

    connection.allowed_gai_family = lambda: socket.AF_INET
    try:
        yield
    finally:
        connection.allowed_gai_family = original


from enum import Enum

class AgentRunStatus(Enum):
    SUCCESS = "success"
    FAILURE = "failure"

@dataclass(frozen=True)
class AgentRunResult:
    """Container for agent job outcome metadata and agent-specific data."""

    job_id: Optional[str]
    created_at: Optional[str]
    completed_at: Optional[str]
    duration_seconds: Optional[float]
    status: Optional[AgentRunStatus]
    total_input_tokens: Optional[int]
    total_output_tokens: Optional[int]
    cost: Optional[float]
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.job_id,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
            "duration_seconds": self.duration_seconds,
            "status": self.status.value if self.status is not None else None,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "cost": self.cost,
            "data": self.data,
        }


class AgentHandler(ABC):
    """Minimal base class for agent integrations."""

    def __init__(
        self,
        api_host: str,
        api_key: str,
        *,
        name: Optional[str] = None,
        session: Optional[requests.Session] = None,
    ) -> None:
        self._api_host = api_host.rstrip("/")
        self._api_key = api_key
        self._session = session or requests.Session()
        self._name = name or self.__class__.__name__

    @property
    def api_host(self) -> str:
        return self._api_host

    @property
    def api_key(self) -> str:
        return self._api_key

    @property
    def name(self) -> str:
        """Human-readable name for this agent handler."""
        return self._name

    @property
    def session(self) -> requests.Session:
        return self._session

    @abstractmethod
    def run_task(self, task: "TaskDefinition") -> AgentRunResult:
        """Execute the agent task for the provided benchmark task."""

    def close(self) -> None:
        self.session.close()


class NoOpAgentHandler(AgentHandler):
    """Agent handler that does nothing - for baseline runs without an agent."""

    def __init__(self, *, name: Optional[str] = None) -> None:
        super().__init__(api_host="", api_key="", name=name or "no-op")

    def run_task(self, task: "TaskDefinition") -> AgentRunResult:
        """Return a success result without actually running an agent."""
        return AgentRunResult(
            job_id=None,
            created_at=None,
            completed_at=None,
            duration_seconds=None,
            status=None,
            total_input_tokens=None,
            total_output_tokens=None,
            cost=None,
            data={},
        )

    def close(self) -> None:
        """No-op close - no session to close."""
        pass


class LegacyUseAgentHandler(AgentHandler):
    """Concrete handler for the legacy-use agent."""

    SUCCESS_STATUSES = {"success"}
    FAILURE_STATUSES = {"error", "paused", "timeout"}
    TERMINAL_STATUSES = SUCCESS_STATUSES | FAILURE_STATUSES

    def __init__(
        self,
        api_host: str,
        api_key: str,
        *,
        target_id: str,
        model: str | None = None,
        provider: str | None = None,
        region: str | None = None,
        mode: str = MODE_CUSTOM,
        poll_interval: int = 5,
        timeout_seconds: int = 60 * 15, 
        cost_per_token_input: float = 3.0,
        cost_per_token_output: float = 15.0,
        name: Optional[str] = None,
        session: Optional[requests.Session] = None,
    ) -> None:
        super().__init__(api_host, api_key, name=name, session=session)
        self.target_id = target_id
        self.model = model
        self.provider = provider
        self.mode = mode or MODE_CUSTOM
        self.region = region
        self._poll_interval = poll_interval
        self._timeout_seconds = timeout_seconds
        self._cost_per_token_input = cost_per_token_input
        self._cost_per_token_output = cost_per_token_output

    def run_task(self, task: "TaskDefinition") -> AgentRunResult:
        job_response = self._trigger_job(task)
        job_id: Optional[str] = None
        try:
            job_id = self._extract_job_id(job_response)
            final_payload = self._wait_for_completion(job_id)
            if final_payload.get("status") in self.FAILURE_STATUSES:
                self._resolve_job(job_id, reason=f"Job ended with status {final_payload.get('status')}")
        except Exception as exc:
            if job_id is not None:
                try:
                    self._interrupt_and_resolve_job(job_id, reason=str(exc))
                except Exception as exc2:
                    logger.error("Failed to resolve job %s: %s", job_id, exc2)
            logger.error("Failed to run task %s: %s", task.id, exc)
            return AgentRunResult(
                job_id=None,
                created_at=None,
                completed_at=None,
                duration_seconds=None,
                status=AgentRunStatus.FAILURE,
                total_input_tokens=None,
                total_output_tokens=None,
                cost=None,
                data={"error": str(exc)},
            )
        return self._build_result(job_response, final_payload)

    def _trigger_job(self, task: "TaskDefinition") -> Dict[str, Any]:
        url = f"{self.api_host}/targets/{self.target_id}/jobs/"
        headers = self._build_headers()
        payload = self._build_payload(task)

        logger.info("Triggering legacy-use job for task %s at %s", task.id, url)
        with _ipv4_only():
            response = self.session.post(url, headers=headers, json=payload, timeout=30)
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            logger.error(
                "Failed to trigger legacy-use job for task %s: %s %s - %s",
                task.id,
                response.status_code,
                response.text,
                payload
            )
            raise RuntimeError(
                f"Failed to trigger legacy-use job: {response.status_code} - {response.text}"
            ) from exc

        logger.debug("Trigger response for task %s: %s", task.id, response.text)
        return response.json()

    def _wait_for_completion(self, job_id: str) -> Dict[str, Any]:
        start_time = time.time()

        while True:
            elapsed = time.time() - start_time
            if elapsed > self._timeout_seconds:
                logger.warning(
                    "Job %s timed out after %.1fs while waiting for completion",
                    job_id,
                    elapsed,
                )
                cleanup_payload = self._interrupt_and_resolve_job(job_id, reason="Job timed out")
                cleanup_status = str(cleanup_payload.get("status", "")).lower()
                if cleanup_status in self.TERMINAL_STATUSES:
                    return cleanup_payload
                return {
                    "status": "timeout",
                    "id": job_id,
                    "elapsed_time": elapsed,
                }

            try:
                payload = self._get_job(job_id)
            except requests.RequestException as exc:
                self._log_poll_error(job_id, exc)
                time.sleep(self._poll_interval)
                continue

            status = str(payload.get("status", "")).lower()
            logger.info(
                "Job %s polled status %s (elapsed %.1fs)",
                job_id,
                status,
                elapsed,
            )
            if status in self.TERMINAL_STATUSES:
                logger.info("Job %s reached terminal status %s", job_id, status)
                return payload

            time.sleep(self._poll_interval)
    
    def _interrupt_job(self, job_id: str) -> Dict[str, Any]:
        try:
            url = f"{self.api_host}/targets/{self.target_id}/jobs/{job_id}/interrupt/"
            headers = self._build_headers()
            body = {
                "reason": "Job interrupted",
            }
            with _ipv4_only():
                response = self.session.post(url, headers=headers, json=body, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as exc:
            logger.error("Failed to interrupt job %s: %s %s", job_id, response.status_code, response.text)
            raise RuntimeError(f"Failed to interrupt job: {response.status_code} - {response.text}") from exc

    def _get_job(self, job_id: str) -> Dict[str, Any]:
        url = f"{self.api_host}/targets/{self.target_id}/jobs/{job_id}"
        headers = self._build_headers()
        with _ipv4_only():
            response = self.session.get(url, headers=headers, timeout=30)
        response.raise_for_status()
        return response.json()

    def _resolve_job(self, job_id: str, *, reason: str = "Job timed out") -> Dict[str, Any]:
        try:
            url = f"{self.api_host}/targets/{self.target_id}/jobs/{job_id}/resolve/"
            headers = self._build_headers()
            body = {
                "reason": reason,
            }
            with _ipv4_only():
                response = self.session.post(url, headers=headers, json=body, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as exc:
            if (
                response.status_code == 400
                and "Cannot resolve job in status success" in response.text
            ):
                logger.info("Job %s was already successful before resolve", job_id)
                return {"id": job_id, "status": "success"}
            logger.error("Failed to resolve job %s: %s %s", job_id, response.status_code, response.text)
            raise RuntimeError(f"Failed to resolve job: {response.status_code} - {response.text}") from exc
        except Exception as exc:
            logger.error("Failed to resolve job %s: %s", job_id, exc)
            raise RuntimeError(f"Failed to resolve job: {exc}") from exc

    def _interrupt_and_resolve_job(self, job_id: str, *, reason: str) -> Dict[str, Any]:
        self._interrupt_job(job_id)
        time.sleep(self._poll_interval)
        payload = self._get_job(job_id)
        status = str(payload.get("status", "")).lower()
        logger.info("Job %s status after interrupt is %s (%s)", job_id, status, reason)
        if status in self.TERMINAL_STATUSES:
            logger.info("Job %s reached terminal status %s after interrupt", job_id, status)
            return payload
        return self._resolve_job(job_id, reason=reason)

    def _log_poll_error(self, job_id: str, exc: requests.RequestException) -> None:
        response = getattr(exc, "response", None)
        if response is not None:
            logger.warning(
                "Error polling job %s: %s %s",
                job_id,
                response.status_code,
                response.text,
            )
            return
        logger.warning("Error polling job %s: %s", job_id, exc)

    def _build_headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-API-Key": self.api_key,
            "X-Distinct-ID": "Benchmark-Agent",
        }

    def _build_payload(self, task: "TaskDefinition") -> Dict[str, Any]:
        api_name = task.name
        if self.mode == MODE_GENERATED_PROMPT:
            api_name = f"{GEN_API_PREFIX}{api_name}"

        payload: Dict[str, Any] = {
            "api_name": api_name,
            "parameters": dict(task.parameters or {}),
        }

        if self.model:
            payload["model"] = self.model

        if self.provider:
            payload["provider"] = self.provider
        
        if self.region:
            payload["region"] = self.region

        logger.debug(
            "Built legacy-use payload for task %s: model=%s provider=%s region=%s",
            task.id,
            self.model,
            self.provider,
            self.region,
        )
        return payload

    def _build_result(
        self,
        job_response: Dict[str, Any],
        final_payload: Dict[str, Any],
    ) -> AgentRunResult:
        payload = final_payload or {}

        job_id = payload.get("id") or job_response.get("id")
        status = payload.get("status")
        created_at = payload.get("created_at")
        completed_at = payload.get("completed_at")
        duration_raw = payload.get("duration_seconds")
        total_input_tokens = payload.get("total_input_tokens", 0)
        total_output_tokens = payload.get("total_output_tokens", 0)
        cost = (total_input_tokens * self._cost_per_token_input / 1_000_000) + (total_output_tokens * self._cost_per_token_output / 1_000_000)


        try:
            duration_seconds = float(duration_raw) if duration_raw is not None else None
        except (TypeError, ValueError):  # pragma: no cover - external data may vary
            duration_seconds = None
            
        if status in self.FAILURE_STATUSES:
            status = AgentRunStatus.FAILURE
        else:
            status = AgentRunStatus.SUCCESS

        extra = dict(payload)
        for key in (
            "id",
            "created_at",
            "completed_at",
            "duration_seconds",
            "status",
        ):
            extra.pop(key, None)

        return AgentRunResult(
            job_id=str(job_id) if job_id is not None else None,
            created_at=str(created_at) if created_at is not None else None,
            completed_at=str(completed_at) if completed_at is not None else None,
            duration_seconds=duration_seconds,
            status=status,
            total_input_tokens=total_input_tokens,
            total_output_tokens=total_output_tokens,
            cost=cost,
            data=extra,
        )

    @staticmethod
    def _extract_job_id(job_response: Dict[str, Any]) -> str:
        for key in ("id", "job_id", "jobId"):
            value = job_response.get(key)
            if value:
                return str(value)
        raise ValueError("Legacy-use response did not include a job identifier")
