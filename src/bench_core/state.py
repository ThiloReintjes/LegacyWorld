from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Set, Union

from .service_client import SystemSnapshot, WindowEntry


@dataclass(frozen=True)
class FileExpectation:
    path: str
    sha256: str | None = None

    def key(self) -> str:
        return _normalise_path(self.path)


@dataclass(frozen=True)
class WindowExpectation:
    title: str
    process_name: str | None = None
    class_name: str | None = None

    def matches(self, entry: WindowEntry) -> bool:
        print("Window entry:")
        print(entry)
        print("Window expectation:")
        print(self)
        if self.title:
            if self.title.lower() not in entry.title.lower():
                return False

        if self.process_name:
            if not entry.process_name or entry.process_name.lower() != self.process_name.lower():
                return False

        if self.class_name:
            if not entry.class_name or entry.class_name.lower() != self.class_name.lower():
                return False

        return True


@dataclass
class StateDefinition:
    present_files: List[FileExpectation] = field(default_factory=list)
    absent_files: List[str] = field(default_factory=list)
    allow_unexpected_files: bool = False
    present_windows: List[Union[WindowExpectation, str]] = field(default_factory=list)
    absent_windows: List[Union[WindowExpectation, str]] = field(default_factory=list)
    allow_unexpected_windows: bool = True

    def verify(self, snapshot: SystemSnapshot, label: str) -> None:
        files_by_path = {entry.key(): entry for entry in snapshot.files}
        expected_keys: Set[str] = set()

        for item in self.present_files:
            expected_keys.add(item.key())
            entry = files_by_path.get(item.key())
            if entry is None:
                raise AssertionError(f"{label}: expected file '{item.path}' is missing")

            if item.sha256 and entry.sha256_hex:
                if entry.sha256_hex.lower() != item.sha256.lower():
                    raise AssertionError(
                        f"{label}: file '{item.path}' has unexpected sha256 "
                        f"(expected {item.sha256}, got {entry.sha256_hex})"
                    )
            elif item.sha256 and not entry.sha256_hex:
                raise AssertionError(f"{label}: snapshot missing sha256 for '{item.path}'")

        for path in self.absent_files:
            key = _normalise_path(path)
            expected_keys.add(key)
            if key in files_by_path:
                raise AssertionError(f"{label}: file '{path}' must not exist")


        if not self.allow_unexpected_files:
            unexpected = [entry.relative_path for entry in snapshot.files if entry.key() not in expected_keys]
        else:
            unexpected = []

        if unexpected:
            joined = ", ".join(sorted(unexpected))
            raise AssertionError(f"{label}: unexpected files present: {joined}")

        if self.present_windows or self.absent_windows or not self.allow_unexpected_windows:
            if snapshot.open_windows_error:
                raise AssertionError(f"{label}: open windows unavailable: {snapshot.open_windows_error}")

            present_windows = [_coerce_window_expectation(item) for item in self.present_windows]
            absent_windows = [_coerce_window_expectation(item) for item in self.absent_windows]

            print("Present windows:")
            print(present_windows)
            print("Absent windows:")
            print(absent_windows)
            print("Snapshot open windows:")
            print(snapshot.open_windows)

            for expectation in present_windows:
                if not any(expectation.matches(entry) for entry in snapshot.open_windows):
                    raise AssertionError(f"{label}: expected window '{expectation.title}' is missing")

            for expectation in absent_windows:
                if any(expectation.matches(entry) for entry in snapshot.open_windows):
                    raise AssertionError(f"{label}: window '{expectation.title}' must not be open")

            if not self.allow_unexpected_windows:
                unexpected_windows = [
                    entry.title
                    for entry in snapshot.open_windows
                    if not any(expectation.matches(entry) for expectation in present_windows)
                ]
                if unexpected_windows:
                    joined = ", ".join(sorted(set(unexpected_windows)))
                    raise AssertionError(f"{label}: unexpected windows present: {joined}")


def _normalise_path(path: str) -> str:
    return path.replace("\\", "/").strip().lower()


def _coerce_window_expectation(value: Union[WindowExpectation, str]) -> WindowExpectation:
    if isinstance(value, WindowExpectation):
        return value
    return WindowExpectation(title=str(value))
