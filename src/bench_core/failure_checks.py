from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from .benchmark import Bench, TaskDefinition
from .service_client import SystemSnapshot

FileManifest = Dict[str, Tuple[int, str | None]]


def build_file_manifest(snapshot: SystemSnapshot) -> FileManifest:
    return {
        entry.key(): (
            entry.length,
            entry.sha256_hex.lower() if entry.sha256_hex is not None else None,
        )
        for entry in snapshot.files
    }


def collect_working_directory_manifest(
    _bench: Bench,
    snapshot: SystemSnapshot,
    _task: TaskDefinition,
) -> Dict[str, Any]:
    return {
        "files_truncated": snapshot.files_truncated,
        "manifest": build_file_manifest(snapshot),
    }


def assert_manifest_unchanged(
    before_manifest: FileManifest,
    after_snapshot: SystemSnapshot,
    *,
    before_truncated: bool,
    label: str,
) -> None:
    if before_truncated:
        raise AssertionError(f"{label}: initial snapshot files were truncated")
    if after_snapshot.files_truncated:
        raise AssertionError(f"{label}: final snapshot files were truncated")

    after_manifest = build_file_manifest(after_snapshot)
    added = sorted(set(after_manifest) - set(before_manifest))
    removed = sorted(set(before_manifest) - set(after_manifest))
    modified = sorted(
        key
        for key in set(before_manifest) & set(after_manifest)
        if before_manifest[key] != after_manifest[key]
    )
    if not (added or removed or modified):
        return

    changes: list[str] = []
    if added:
        changes.append("added: " + ", ".join(added[:5]))
    if removed:
        changes.append("removed: " + ", ".join(removed[:5]))
    if modified:
        changes.append("modified: " + ", ".join(modified[:5]))
    raise AssertionError(f"{label}: working directory changed ({'; '.join(changes)})")


def validate_working_directory_unchanged(
    _bench: Bench,
    _before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    _agent_result: Optional[Any],
    task: TaskDefinition,
    context: Dict[str, Any] | None,
) -> None:
    if not context:
        raise AssertionError("Baseline working directory manifest missing from before_run context")
    manifest = context.get("manifest")
    before_truncated = bool(context.get("files_truncated"))
    if not isinstance(manifest, dict):
        raise AssertionError("Baseline working directory manifest missing from before_run context")

    assert_manifest_unchanged(
        manifest,
        after_snapshot,
        before_truncated=before_truncated,
        label=f"{task.id} failure state",
    )
