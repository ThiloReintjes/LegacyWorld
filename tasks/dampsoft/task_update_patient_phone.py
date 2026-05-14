from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import pandas as pd

from bench_core import StateDefinition, TaskDefinition
from bench_core.agents import AgentRunResult
from bench_core.benchmark import Bench
from bench_core.dbf_utils import dataframe_delta, delta_has_changes, fetch_dbf_dataframe
from bench_core.service_client import SystemSnapshot

logger = logging.getLogger(__name__)

_PATIENT_DBF = "PATIENT.DBF"
_PHONE_FIELD_CANDIDATES = ("TELEFON", "TEL", "PHONE", "PHONENO", "TELNR")

description = """
The goal of this task is to update the phone number of an existing patient in DSWin (Dampsoft).
One needs to search for the patient (by patient number), open the patient details, update the phone number,
and save the change. Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by fetching the internal DSWin database (PATIENT.DBF) before and after the run.
We compute a delta keyed by the patient primary key, assert that no rows were added/removed, and that
exactly one row was modified. The modified row must contain the updated phone number (matching digits-only).
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical and administrative staff of:
- Company B
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="dampsoft-update-phone",
        name="DSWin - Update Patient Phone",
        software="DSWin",
        is_legacy=True,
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
        working_directory="C:\\TDAMP\\DS\\daten\\",
        variants={"baseline": []},
        parameters={
            "patient_number": "1",
            "patient_birthday": "30.03.2000",
            "phone_number": "0151-23456789",
        },
        before_run=collect_initial_state,
        after_run=validate_phone_updated,
        after_failure=validate_phone_update_failure,
    )


def _working_directory(task: TaskDefinition, snapshot: SystemSnapshot) -> str | None:
    return task.working_directory or snapshot.working_directory

def _snapshot_to_csv_prefix(snapshot_label: str, dbf_name: str) -> str:
    stem = dbf_name.lower().replace(".dbf", "")
    return f"{snapshot_label}_{stem}.csv"


def _digits_only(text: str) -> str:
    return "".join(ch for ch in str(text) if ch.isdigit())


def _find_phone_field(columns: list[str]) -> str:
    # Prefer canonical DSWin field name, otherwise fall back to common alternatives.
    by_upper = {col.upper(): col for col in columns}
    for candidate in _PHONE_FIELD_CANDIDATES:
        if candidate in by_upper:
            return by_upper[candidate]
    raise AssertionError(
        f"{_PATIENT_DBF}: could not find phone field in columns={sorted(columns)}"
    )


def collect_initial_state(
    bench: Bench,
    snapshot: SystemSnapshot,
    task: TaskDefinition,
) -> Dict[str, pd.DataFrame]:
    working_directory = _working_directory(task, snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    baseline_patient = fetch_dbf_dataframe(snapshot, bench._svc, _PATIENT_DBF)
    logger.info("Collected baseline %s rows: %s", _PATIENT_DBF, len(baseline_patient))
    return {_PATIENT_DBF: baseline_patient}


def validate_phone_updated(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict[str, pd.DataFrame] | None,
) -> None:
    if not context or _PATIENT_DBF not in context:
        raise AssertionError(f"Baseline {_PATIENT_DBF} data missing from before_run context")

    baseline_patient = context[_PATIENT_DBF]

    working_directory = _working_directory(task, after_snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    current_patient = fetch_dbf_dataframe(after_snapshot, bench._svc, _PATIENT_DBF)
    current_patient.to_csv(_snapshot_to_csv_prefix("phone_current", _PATIENT_DBF), index=False)
    logger.info("Collected current %s rows: %s", _PATIENT_DBF, len(current_patient))

    delta = dataframe_delta(baseline_patient, current_patient, ["PK"])
    if not delta["added"].empty or not delta["removed"].empty:
        raise AssertionError(
            "PATIENT.DBF: expected no added or removed rows "
            f"(added={len(delta['added'])}, removed={len(delta['removed'])})"
        )

    if len(delta["modified"]) != 1:
        raise AssertionError(
            f"PATIENT.DBF: expected exactly 1 modified row, found {len(delta['modified'])}"
        )

    modified_row = delta["modified"][0]["after"]
    phone_field = _find_phone_field(list(current_patient.columns))
    actual_phone = _digits_only(modified_row.get(phone_field, ""))
    expected_phone = _digits_only(task.parameters.get('phone_number'))
    if actual_phone != expected_phone:
        raise AssertionError(
            "PATIENT.DBF: phone number mismatch "
            f"(expected '{expected_phone}', got '{actual_phone}')"
        )

    logger.info("PATIENT.DBF validation succeeded")


def validate_phone_update_failure(
    bench: Bench,
    _before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    _agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict[str, pd.DataFrame] | None,
) -> None:
    if not context or _PATIENT_DBF not in context:
        raise AssertionError(f"Baseline {_PATIENT_DBF} data missing from before_run context")

    baseline_patient = context[_PATIENT_DBF]

    working_directory = _working_directory(task, after_snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    current_patient = fetch_dbf_dataframe(after_snapshot, bench._svc, _PATIENT_DBF)
    delta = dataframe_delta(baseline_patient, current_patient, ["PK"])
    if delta_has_changes(delta):
        raise AssertionError(
            "PATIENT.DBF changed during failed run "
            f"(added={len(delta['added'])}, removed={len(delta['removed'])}, modified={len(delta['modified'])})"
        )
