from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Optional

import pandas as pd

from bench_core import StateDefinition, TaskDefinition
from bench_core.agents import AgentRunResult
from bench_core.benchmark import Bench
from bench_core.dbf_utils import dataframe_delta, delta_has_changes, fetch_dbf_dataframe
from bench_core.service_client import SystemSnapshot

logger = logging.getLogger(__name__)

_PATIENT_DBF = "PATIENT.DBF"
_PRIMARY_ENCODING = "cp1252"
_FALLBACK_ENCODING = "latin-1"

description = """
The goal of this task is to add a new patient to dentist software Dampsoft. One needs to fill in various information about the patient, and navigate an array of different input fields and methods, ranging from a simple text, over dropdowns to date pickers.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by fetching the interal database of dampsoft. 
We compare the pre-run and post-run database snapshots, asserting that only one row was added, and checking that the new row's information exactly matches the expected information from the task parameters.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical and administrative staff of:
- Company B
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="dampsoft-add-new-patient",
        name="DSWin - Add New Patient",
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
            "name": "Mustermann",
            "first_name": "Max",
            "birthday": "01.01.2000",
            "gender": "male",
            "street": "Musterstrasse 1",
            "zip_city": "12345 - Anytown",
            "phone": "123-456-7890",
            "insurance_number": "1234567890",
        },
        before_run=collect_initial_state,
        after_run=validate_new_patient,
        after_failure=validate_new_patient_failure,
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
    # baseline_patient.to_csv(_snapshot_to_csv_prefix("baseline", _PATIENT_DBF), index=False)
    logger.info("Collected baseline %s rows: %s", _PATIENT_DBF, len(baseline_patient))

    return {_PATIENT_DBF: baseline_patient}


def validate_new_patient(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    _context: Dict[str, pd.DataFrame] | None,
) -> None:
    if not _context or _PATIENT_DBF not in _context:
        raise AssertionError("Baseline PATIENT data missing from before_run context")

    baseline_patient = _context[_PATIENT_DBF]

    working_directory = _working_directory(task, after_snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    current_patient = _load_dbf_dataframe(bench, after_snapshot, _PATIENT_DBF)
    # current_patient.to_csv(_snapshot_to_csv_prefix("current", _PATIENT_DBF), index=False)
    logger.info("Stored current %s rows: %s", _PATIENT_DBF, len(current_patient))

    delta = dataframe_delta(baseline_patient, current_patient, ["PK"])
    added_rows = delta["added"]

    logger.info(
        "%s delta summary: added=%s removed=%s modified=%s",
        _PATIENT_DBF,
        len(added_rows),
        len(delta["removed"]),
        len(delta["modified"]),
    )

    if added_rows.empty:
        raise AssertionError("PATIENT.DBF: expected a new patient entry")

    if len(added_rows) > 1:
        raise AssertionError(
            f"PATIENT.DBF: expected one new patient row, found {len(added_rows)}"
        )

    new_patient = added_rows.iloc[0]
    _validate_patient_row(new_patient, task.parameters)
    logger.info("PATIENT.DBF validation succeeded")


def validate_new_patient_failure(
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
            "PATIENT.DBF changed during failed run "
            f"(added={len(delta['added'])}, removed={len(delta['removed'])}, modified={len(delta['modified'])})"
        )


def _validate_patient_row(row: pd.Series, parameters: Dict[str, Any]) -> None:
    mismatches: list[str] = []

    def field_value(field: str) -> str:
        value = row.get(field)
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return ""
        return str(value).strip()

    def digits_only(text: str) -> str:
        return "".join(ch for ch in text if ch.isdigit())

    def cleaned_location(text: str) -> str:
        return "".join(ch.lower() for ch in text if ch.isalnum())

    def parse_date(text: str) -> datetime | None:
        text = text.strip()
        if not text:
            return None
        for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
        return None

    actual_name = field_value("NAME")
    expected_name = (parameters.get("name") or "").strip()
    if expected_name and actual_name != expected_name:
        mismatches.append(f"NAME expected '{expected_name}' got '{actual_name}'")

    actual_first_name = field_value("VORNAME")
    expected_first_name = (parameters.get("first_name") or "").strip()
    if expected_first_name and actual_first_name != expected_first_name:
        mismatches.append(f"VORNAME expected '{expected_first_name}' got '{actual_first_name}'")

    actual_gender = field_value("GESCHLECHT").upper()
    expected_gender_raw = (parameters.get("gender") or "").strip()
    if expected_gender_raw:
        expected_gender = expected_gender_raw.upper()
        if expected_gender not in {"M", "W"}:
            expected_gender = expected_gender[:1]
        if actual_gender != expected_gender:
            mismatches.append(f"GESCHLECHT expected '{expected_gender}' got '{actual_gender}'")

    actual_birthday_value = field_value("GEBDATP")
    expected_birthday_raw = (parameters.get("birthday") or "").strip()
    if expected_birthday_raw:
        expected_date = parse_date(expected_birthday_raw)
        actual_date = parse_date(actual_birthday_value)
        if expected_date and actual_date:
            if actual_date.date() != expected_date.date():
                mismatches.append(
                    f"GEBDATP expected '{expected_date.date()}' got '{actual_date.date()}'"
                )
        elif actual_birthday_value != expected_birthday_raw:
            mismatches.append(
                f"GEBDATP expected '{expected_birthday_raw}' got '{actual_birthday_value}'"
            )

    actual_street = field_value("PATSTRA")
    expected_street = (parameters.get("street") or "").strip()
    if expected_street and actual_street != expected_street:
        mismatches.append(f"PATSTRA expected '{expected_street}' got '{actual_street}'")

    actual_patort = field_value("PATORT")
    expected_zip_city = (parameters.get("zip_city") or "").strip()
    if expected_zip_city:
        if cleaned_location(actual_patort) != cleaned_location(expected_zip_city):
            mismatches.append(f"PATORT expected '{expected_zip_city}' got '{actual_patort}'")

    actual_phone = field_value("TELEFON")
    expected_phone = (parameters.get("phone") or "").strip()
    if expected_phone:
        if digits_only(actual_phone) != digits_only(expected_phone):
            mismatches.append(f"TELEFON expected '{expected_phone}' got '{actual_phone}'")

    actual_insurance = field_value("KKNR")
    expected_insurance = (parameters.get("insurance_number") or "").strip()
    if expected_insurance:
        if digits_only(actual_insurance) != digits_only(expected_insurance):
            mismatches.append(
                f"KKNR expected '{expected_insurance}' got '{actual_insurance}'"
            )

    if mismatches:
        raise AssertionError("PATIENT.DBF: new patient row mismatch - " + "; ".join(mismatches))
