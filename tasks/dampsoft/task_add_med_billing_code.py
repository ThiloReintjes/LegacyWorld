
from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, Optional

import pandas as pd

from bench_core import TaskDefinition, StateDefinition
from bench_core.agents import AgentRunResult
from bench_core.benchmark import Bench
from bench_core.dbf_utils import dataframe_delta, delta_has_changes, fetch_dbf_dataframe
from bench_core.service_client import SystemSnapshot

logger = logging.getLogger(__name__)

_PATIENT_DBF = "PATINFO.DBF"

_PRIMARY_ENCODING = "cp1252"
_FALLBACK_ENCODING = "latin-1"


description = """
The goal of this task is to add a new medical billing code to the documentation of a patients visit.
This needs to be done, by searching for a patient by its patient number, selecting its record, adding the medical billing code, along with date and insurance type.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by fetching the interal database of dampsoft. 
We compare the pre-run and post-run database snapshots, asserting that only one row was added, 
and checking that the new row's INFO field exactly matches the expected medical billing code from the task parameters.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical and administrative staff of:
- Company B
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="dampsoft-add-med-billing-code",
        name="DSWin - Add Medical Billing Code",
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
            "doctor_id": "13",
            "coding_strings": ["06.03.25 KK 01", "06.03.25 KK Ä1"]
        },
        before_run=collect_initial_state,
        after_run=validate_med_billing_code,
        after_failure=validate_med_billing_code_failure,
    )



def _working_directory(task: TaskDefinition, snapshot: SystemSnapshot) -> str | None:
    return task.working_directory or snapshot.working_directory


def _snapshot_to_csv_prefix(snapshot_label: str, dbf_name: str) -> str:
    stem = dbf_name.lower().replace(".dbf", "")
    return f"{snapshot_label}_{stem}.csv"


def _load_dbf_dataframe(
    bench: Bench,
    snapshot: SystemSnapshot,
    dbf: str,
) -> pd.DataFrame:
    try:
        return fetch_dbf_dataframe(snapshot, bench._svc, dbf, encoding=_PRIMARY_ENCODING)
    except UnicodeDecodeError:
        logger.warning(
            "Decoding %s with %s failed; retrying with %s",
            dbf,
            _PRIMARY_ENCODING,
            _FALLBACK_ENCODING,
        )
        return fetch_dbf_dataframe(snapshot, bench._svc, dbf, encoding=_FALLBACK_ENCODING)


def collect_initial_state(
    bench: Bench,
    snapshot: SystemSnapshot,
    task: TaskDefinition,
) -> Dict[str, pd.DataFrame]:
    working_directory = _working_directory(task, snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    baseline_patient = _load_dbf_dataframe(bench, snapshot, _PATIENT_DBF)
    baseline_patient.to_csv(_snapshot_to_csv_prefix("baseline", _PATIENT_DBF), index=False)
    logger.info("Collected baseline %s rows: %s", _PATIENT_DBF, len(baseline_patient))

    return {_PATIENT_DBF: baseline_patient}


def validate_med_billing_code(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict[str, pd.DataFrame] | None,
) -> None:
    # safe csv
    if not context or _PATIENT_DBF not in context:
        raise AssertionError("Baseline PATIENT data missing from before_run context")

    baseline_patient = context[_PATIENT_DBF]

    current_patient = _load_dbf_dataframe(bench, after_snapshot, _PATIENT_DBF)
    current_patient.to_csv(_snapshot_to_csv_prefix("current", _PATIENT_DBF), index=False)
    logger.info("Collected current %s rows: %s", _PATIENT_DBF, len(current_patient))

    delta = dataframe_delta(baseline_patient, current_patient, ["PK"])
    added_rows = delta["added"]
    expected_added_rows = len(task.parameters.get("coding_strings"))

    if not delta["removed"].empty or delta["modified"]:
        raise AssertionError(
            "PATIENTINFO.DBF: unexpected non-additive changes "
            f"(removed={len(delta['removed'])}, modified={len(delta['modified'])})"
        )

    if len(added_rows) != expected_added_rows:
        raise AssertionError(
            f"PATIENTINFO.DBF: expected {expected_added_rows} new patient rows, found {len(added_rows)}"
        )

    coding_strings = task.parameters.get("coding_strings")
    coding_strings_count = len(coding_strings)
    
    last_coding_strings_rows = added_rows.tail(coding_strings_count).to_dict(orient="records")
        
    for row, coding_string in zip(last_coding_strings_rows, coding_strings):
        input_date = coding_string.split(" ")[0]
        input_coding_type = coding_string.split(" ")[1].strip().upper()
        input_coding_code = coding_string.split(" ")[2].strip().upper()

        row_type = row["ITYPE"].strip().upper()
        row_coding_code = row["INFO"].strip().upper()

        if input_coding_type != row_type:
            raise AssertionError("PATIENTINFO.DBF: input coding type mismatch "
                                 f"(expected '{input_coding_type}', got '{row_type}')")

        if input_coding_code != row_coding_code:
            raise AssertionError("PATIENTINFO.DBF: input coding code mismatch "
                                 f"(expected '{input_coding_code}', got '{row_coding_code}')")
        
    logger.info("PATIENTINFO.DBF validation succeeded")


def validate_med_billing_code_failure(
    bench: Bench,
    _before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    _agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict[str, pd.DataFrame] | None,
) -> None:
    if not context or _PATIENT_DBF not in context:
        raise AssertionError("Baseline PATIENT data missing from before_run context")

    baseline_patient = context[_PATIENT_DBF]

    working_directory = _working_directory(task, after_snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    current_patient = _load_dbf_dataframe(bench, after_snapshot, _PATIENT_DBF)
    delta = dataframe_delta(baseline_patient, current_patient, ["PK"])
    if delta_has_changes(delta):
        raise AssertionError(
            "PATIENTINFO.DBF changed during failed run "
            f"(added={len(delta['added'])}, removed={len(delta['removed'])}, modified={len(delta['modified'])})"
        )
