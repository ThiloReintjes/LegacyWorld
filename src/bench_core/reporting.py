from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .benchmark import TaskDefinition, TaskRunOutcome, TaskRunStatus
from .service_client import FileEntry, SystemSnapshot


def save_report(
    outcome: TaskRunOutcome,
    task: TaskDefinition,
    output_dir: Path | None = None,
    mode: Optional[str] = None,
) -> Path:
    directory = output_dir or Path("bench_results")
    directory.mkdir(parents=True, exist_ok=True)

    variant_name = task.resolve_variant_name(outcome.variant_name)
    variant_slug = _slugify_variant(variant_name)

    # If we have a run-specific directory, use simpler filename
    # Otherwise include timestamp for backwards compatibility
    status_slug = outcome.status.value
    if output_dir:
        filename = f"task-{task.id}-{variant_slug}_{status_slug}.json"
    else:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        filename = f"{timestamp}_task-{task.id}-{variant_slug}_{status_slug}.json"
    
    report_path = directory / filename

    payload = _build_payload(outcome=outcome, task=task, variant_name=variant_name, mode=mode)
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)

    return report_path


def _build_payload(
    outcome: TaskRunOutcome,
    task: TaskDefinition,
    variant_name: str,
    mode: Optional[str],
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat() + "Z",
        "mode": mode,
        "task": {
            "id": task.id,
            "name": task.name,
            "description": task.description,
        },
        "variant": {
            "name": variant_name,
            "slug": _slugify_variant(variant_name),
        },
        "result": {
            "status": outcome.status.value,
            "message": outcome.message,
            "agent": outcome.agent_result.to_dict() if outcome.agent_result else None,
        },
        "snapshots": {
            "initial": outcome.initial_snapshot.to_dict(),
            "final": outcome.final_snapshot.to_dict() if outcome.final_snapshot else None,
        },
    }

    payload["diff"] = _diff_snapshots(outcome.initial_snapshot, outcome.final_snapshot)
    return payload


def _slugify_variant(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip())
    slug = re.sub(r"-+", "-", slug).strip("-")
    return slug or "variant"


def _diff_snapshots(
    initial: SystemSnapshot,
    final: Optional[SystemSnapshot],
) -> Dict[str, Any]:
    if final is None:
        return {
            "status": "no_final_snapshot",
            "created": [],
            "deleted": [],
            "modified": [],
        }

    initial_map = {entry.key(): entry for entry in initial.files}
    final_map = {entry.key(): entry for entry in final.files}

    created = [final_map[key].relative_path for key in final_map.keys() - initial_map.keys()]
    deleted = [initial_map[key].relative_path for key in initial_map.keys() - final_map.keys()]

    modified = []
    for key in initial_map.keys() & final_map.keys():
        before = initial_map[key]
        after = final_map[key]
        if _file_changed(before, after):
            modified.append(after.relative_path)

    return {
        "status": "diffed",
        "created": sorted(created),
        "deleted": sorted(deleted),
        "modified": sorted(modified),
        "initial_truncated": initial.files_truncated,
        "final_truncated": final.files_truncated,
    }


def _file_changed(before: FileEntry, after: FileEntry) -> bool:
    if before.sha256_hex and after.sha256_hex and before.sha256_hex != after.sha256_hex:
        return True
    if before.length != after.length:
        return True
    if before.last_write_time_utc != after.last_write_time_utc:
        return True
    return False


def write_agent_comparison_csv(
    run_summaries: List[Dict[str, Any]], 
    timestamp: str,
    output_dir: Optional[Path] = None,
) -> Path:
    """
    Write a CSV comparing multiple agent runs.
    
    Each row represents one agent run with:
    - Fixed columns: agent_label, mode, run_timestamp, run_started_at, run_completed_at,
      run_wall_time_seconds, run_wall_time_minutes, input_tokens, output_tokens, cost
    - Dynamic task columns: one per task variant showing TaskRunStatus
    - Summary columns: percentage frequencies for each TaskRunStatus
    
    Args:
        run_summaries: List of run summary dicts (one per agent)
        timestamp: Timestamp string for the filename
        output_dir: Directory to write the CSV to (defaults to bench_results)
        
    Returns:
        Path to the created CSV file
    """
    if not run_summaries:
        raise ValueError("Cannot write CSV with empty run_summaries list")
    
    # Collect all unique task_id[variant_name] combinations across all runs
    task_variant_columns: Dict[str, None] = {}
    for run_summary in run_summaries:
        for task_entry in run_summary.get("tasks", []):
            task_id = task_entry.get("task_id", "")
            variant_name = task_entry.get("variant_name", "")
            column_key = f"{task_id}[{variant_name}]"
            task_variant_columns[column_key] = None
    
    # Sort task columns for consistent ordering
    sorted_task_columns = sorted(task_variant_columns.keys())
    
    # Build column headers
    fixed_columns = [
        "agent_label",
        "mode",
        "run_timestamp",
        "run_started_at",
        "run_completed_at",
        "run_wall_time_seconds",
        "run_wall_time_minutes",
        "input_tokens",
        "output_tokens",
        "cost",
    ]
    
    # Summary percentage columns for each TaskRunStatus
    status_percentage_columns = [
        "pct_agent_success_state_valid",
        "pct_agent_success_state_invalid",
        "pct_agent_failure_state_valid",
        "pct_agent_failure_state_invalid",
    ]
    
    fieldnames = fixed_columns + sorted_task_columns + status_percentage_columns
    
    # Write CSV
    if output_dir is None:
        output_dir = Path("bench_results")
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / f"agent_comparison_{timestamp}.csv"
    
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        
        for run_summary in run_summaries:
            agent_metrics = run_summary.get("agent_metrics", {})
            run_wall_time_seconds = run_summary.get("run_wall_time_seconds", "")
            run_wall_time_minutes = ""
            if isinstance(run_wall_time_seconds, (int, float)):
                run_wall_time_minutes = run_wall_time_seconds / 60

            # Build row with fixed columns
            row: Dict[str, Any] = {
                "agent_label": run_summary.get("agent_label", ""),
                "mode": run_summary.get("mode", ""),
                "run_timestamp": run_summary.get("run_timestamp", ""),
                "run_started_at": run_summary.get("run_started_at", ""),
                "run_completed_at": run_summary.get("run_completed_at", ""),
                "run_wall_time_seconds": run_wall_time_seconds,
                "run_wall_time_minutes": run_wall_time_minutes,
                "input_tokens": agent_metrics.get("total_input_tokens", ""),
                "output_tokens": agent_metrics.get("total_output_tokens", ""),
                "cost": agent_metrics.get("total_cost", ""),
            }
            
            # Build a map of task_id[variant_name] -> status for this run
            task_status_map: Dict[str, str] = {}
            for task_entry in run_summary.get("tasks", []):
                task_id = task_entry.get("task_id", "")
                variant_name = task_entry.get("variant_name", "")
                status = task_entry.get("status", "")
                column_key = f"{task_id}[{variant_name}]"
                task_status_map[column_key] = status
            
            # Fill in task columns (empty string if this run didn't have that task/variant)
            for column_key in sorted_task_columns:
                row[column_key] = task_status_map.get(column_key, "")
            
            # Calculate percentage frequencies
            tasks_by_status = run_summary.get("tasks_by_status", {})
            tasks_total = run_summary.get("tasks_total", 0)
            
            if tasks_total > 0:
                row["pct_agent_success_state_valid"] = (
                    tasks_by_status.get(TaskRunStatus.AGENT_SUCCESS_STATE_VALID.value, 0) / tasks_total * 100
                )
                row["pct_agent_success_state_invalid"] = (
                    tasks_by_status.get(TaskRunStatus.AGENT_SUCCESS_STATE_INVALID.value, 0) / tasks_total * 100
                )
                row["pct_agent_failure_state_valid"] = (
                    tasks_by_status.get(TaskRunStatus.AGENT_FAILURE_STATE_VALID.value, 0) / tasks_total * 100
                )
                row["pct_agent_failure_state_invalid"] = (
                    tasks_by_status.get(TaskRunStatus.AGENT_FAILURE_STATE_INVALID.value, 0) / tasks_total * 100
                )
            else:
                row["pct_agent_success_state_valid"] = 0.0
                row["pct_agent_success_state_invalid"] = 0.0
                row["pct_agent_failure_state_valid"] = 0.0
                row["pct_agent_failure_state_invalid"] = 0.0
            
            writer.writerow(row)
    
    return csv_path
