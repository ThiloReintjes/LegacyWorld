from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests
import time


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommandSpec:
    command_path: str
    arguments: Optional[str] = None
    working_directory: Optional[str] = None
    wait_for_exit: bool = True
    timeout_seconds: Optional[int] = None

    def to_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "commandPath": self.command_path,
            "waitForExit": self.wait_for_exit,
        }
        if self.arguments is not None:
            payload["arguments"] = self.arguments
        if self.working_directory is not None:
            payload["workingDirectory"] = self.working_directory
        if self.timeout_seconds is not None:
            payload["timeoutSeconds"] = self.timeout_seconds
        return payload


@dataclass(frozen=True)
class CommandResult:
    success: bool
    message: Optional[str]
    process_id: Optional[int]
    exit_code: Optional[int]
    stdout: Optional[str]
    stderr: Optional[str]

    @classmethod
    def from_json(cls, data: Dict[str, Any]) -> "CommandResult":
        return cls(
            success=bool(data.get("success")),
            message=data.get("message"),
            process_id=data.get("processId"),
            exit_code=data.get("exitCode"),
            stdout=data.get("standardOutput"),
            stderr=data.get("standardError"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "message": self.message,
            "process_id": self.process_id,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
        }


@dataclass(frozen=True)
class FileEntry:
    relative_path: str
    length: int
    last_write_time_utc: datetime
    sha256_hex: Optional[str]
    notes: Optional[str]

    @classmethod
    def from_json(cls, data: Dict[str, Any]) -> "FileEntry":
        timestamp = data.get("lastWriteTimeUtc")
        last_write = datetime.fromisoformat(timestamp) if timestamp else datetime.min
        return cls(
            relative_path=data["relativePath"],
            length=int(data.get("length", 0)),
            last_write_time_utc=last_write,
            sha256_hex=data.get("sha256Hex"),
            notes=data.get("notes"),
        )

    def key(self) -> str:
        return self.relative_path.replace("\\", "/").lower()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "length": self.length,
            "last_write_time_utc": self.last_write_time_utc.isoformat(),
            "sha256_hex": self.sha256_hex,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class WindowEntry:
    title: str
    process_name: Optional[str]
    process_id: Optional[int]
    class_name: Optional[str]
    is_visible: bool
    is_minimized: bool

    @classmethod
    def from_json(cls, data: Dict[str, Any]) -> "WindowEntry":
        return cls(
            title=data.get("title", ""),
            process_name=data.get("processName"),
            process_id=data.get("processId"),
            class_name=data.get("className"),
            is_visible=bool(data.get("isVisible")),
            is_minimized=bool(data.get("isMinimized")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "process_name": self.process_name,
            "process_id": self.process_id,
            "class_name": self.class_name,
            "is_visible": self.is_visible,
            "is_minimized": self.is_minimized,
        }


@dataclass(frozen=True)
class SystemSnapshot:
    captured_at_utc: datetime
    machine_name: str
    working_directory: str
    files: List[FileEntry]
    files_truncated: bool
    open_windows: List[WindowEntry]
    open_windows_error: Optional[str]

    @classmethod
    def from_json(cls, data: Dict[str, Any]) -> "SystemSnapshot":
        captured = data.get("capturedAtUtc")
        files_data = data.get("files", [])
        windows_data = data.get("openWindows", [])
        return cls(
            captured_at_utc=datetime.fromisoformat(captured) if captured else datetime.min,
            machine_name=data.get("machineName", ""),
            working_directory=data.get("workingDirectory", ""),
            files=[FileEntry.from_json(item) for item in files_data],
            files_truncated=bool(data.get("filesTruncated")),
            open_windows=[WindowEntry.from_json(item) for item in windows_data],
            open_windows_error=data.get("openWindowsError"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "captured_at_utc": self.captured_at_utc.isoformat(),
            "machine_name": self.machine_name,
            "working_directory": self.working_directory,
            "files_truncated": self.files_truncated,
            "files": [entry.to_dict() for entry in self.files],
            "open_windows_error": self.open_windows_error,
            "open_windows": [entry.to_dict() for entry in self.open_windows],
        }


class BenchSvcClient:
    DEFAULT_TIMEOUT = 30
    SNAPSHOT_TIMEOUT = 120  # snapshot_state needs more time for hashing files

    def __init__(self, base_url: str, session: Optional[requests.Session] = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._session = session or requests.Session()

    def healthcheck(self, retries: int = 0, delay: int = 0) -> Dict[str, Any]:
        attempt = 0
        while True:
            try:
                return self._request("GET", "healthz/desktop")
            except (requests.ConnectionError, requests.HTTPError, requests.Timeout) as e:
                attempt += 1
                if attempt > retries:
                    raise e
                if isinstance(e, requests.HTTPError) and e.response is not None:
                    logger.debug(
                        "BenchSvc healthcheck received HTTP %s (attempt %s/%s)",
                        e.response.status_code,
                        attempt,
                        retries,
                    )
                elif isinstance(e, requests.Timeout):
                    logger.debug(
                        "BenchSvc healthcheck timed out (attempt %s/%s)",
                        attempt,
                        retries,
                    )
                time.sleep(delay)

    def prepare(self) -> Dict[str, Any]:
        return self._request("POST", "prepare", json={})

    def start_task(self, command: CommandSpec) -> CommandResult:
        data = self._request("POST", "start_task", json=command.to_payload())
        return CommandResult.from_json(data)

    def snapshot_state(self, retries: int = 3, retry_delay: float = 5.0) -> SystemSnapshot:
        """
        Capture a snapshot of the current system state.
        
        Uses a longer timeout and retry logic because this operation involves
        recursively walking directories and computing file hashes, which can
        be slow after VM boot when Windows background processes are still active.
        """
        last_error: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                data = self._request("GET", "snapshot_state", timeout=self.SNAPSHOT_TIMEOUT)
                return SystemSnapshot.from_json(data)
            except (requests.ConnectionError, requests.Timeout) as e:
                last_error = e
                if attempt < retries:
                    delay = retry_delay * (2 ** attempt)  # exponential backoff
                    logger.warning(
                        "snapshot_state attempt %d/%d failed: %s. Retrying in %.1fs...",
                        attempt + 1, retries + 1, e, delay
                    )
                    time.sleep(delay)
                else:
                    logger.error("snapshot_state failed after %d attempts", retries + 1)
        raise last_error  # type: ignore[misc]

    def fetch_file(self, relative_path: str) -> bytes:
        if not relative_path:
            raise ValueError("relative_path must not be empty")

        response = self._request("POST", "fetch_file", json={"relativePath": relative_path})
        content = response.get("content")
        if not isinstance(content, str):
            raise ValueError("BenchSvc fetch_file response missing content")

        try:
            return base64.b64decode(content, validate=True)
        except binascii.Error as exc:  # pragma: no cover - defensive
            raise ValueError("BenchSvc fetch_file response contained invalid base64 content") from exc

    def set_working_directory(self, working_directory: str) -> Dict[str, Any]:
        return self._request("POST", "set_working_directory", json={"workingDirectory": working_directory})

    def execute_event(self, event_type: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("POST", "execute_event", json={"eventType": event_type, "parameters": parameters})

    def _request(
        self,
        method: str,
        path: str,
        json: Optional[Dict[str, Any]] = None,
        timeout: Optional[int] = None,
    ) -> Dict[str, Any]:
        url = f"{self._base_url}/{path.lstrip('/')}"
        response = self._session.request(method, url, json=json, timeout=timeout or self.DEFAULT_TIMEOUT)
        response.raise_for_status()
        return response.json()
