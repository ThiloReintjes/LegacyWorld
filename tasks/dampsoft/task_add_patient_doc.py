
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

description = """
The goal of this task is to add a new documentation to a patient record.
This needs to be done, by searching for a patient by its patient number, 
selecting its record, adding the documentation, along with date and insurance type.
Afterwards, we need to set the software into its original state.
"""

verification_explanation = """
This task is verified by fetching the interal database of dampsoft. 
We compare the pre-run and post-run database snapshots, asserting that only one row was added, 
and checking that the new row's INFO field exactly matches the expected documentation text from the task parameters.
"""

verified_by = """
This task was created in collaboration with, and verified as a real-world task by medical and administrative staff of:
- Company B
"""


def create_task() -> TaskDefinition:
    return TaskDefinition(
        id="dampsoft-add-patient-doc",
        name="DSWin - Add Patient Documentation",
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
            "date": datetime.now().strftime("%d.%m.%y"),
            "documentation": "Das ist die Doku. Ganz wichtig, z wie Zahn und y wie Yes",
            "patient_birthday": "30.03.2000",
            "doctor_id": "13",
            "documentation_type": "KK",
        },
        before_run=collect_initial_state,
        after_run=validate_patient_documentation,
        after_failure=validate_patient_documentation_failure,
    )


def _working_directory(task: TaskDefinition, snapshot: SystemSnapshot) -> str:
    return task.working_directory or snapshot.working_directory


def collect_initial_state(bench: Bench, snapshot: SystemSnapshot, task: TaskDefinition) -> Dict[str, pd.DataFrame]:
    working_directory = _working_directory(task, snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    baseline_patinfo = fetch_dbf_dataframe(snapshot, bench._svc, "PATINFO.DBF")
    # save as csv
    # baseline_patinfo.to_csv("baseline_patinfo.csv", index=False)
    logger.info("Collected baseline PATINFO rows: %s", len(baseline_patinfo))
    return {"PATINFO.DBF": baseline_patinfo}


def validate_patient_documentation(
    bench: Bench,
    before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict[str, pd.DataFrame] | None,
) -> None:
    documentation = task.parameters.get("documentation")

    if not context or "PATINFO.DBF" not in context:
        raise AssertionError("Baseline PATINFO data missing from before_run context")

    baseline_patinfo = context["PATINFO.DBF"]

    working_directory = _working_directory(task, after_snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    current_patinfo = fetch_dbf_dataframe(after_snapshot, bench._svc, "PATINFO.DBF")
    # save as csv
    # current_patinfo.to_csv("current_patinfo.csv", index=False)

    delta = dataframe_delta(baseline_patinfo, current_patinfo, ["PK"])
    added_rows = delta["added"]

    logger.info(
        "PATINFO delta summary: added=%s removed=%s modified=%s",
        len(added_rows),
        len(delta["removed"]),
        len(delta["modified"]),
    )

    if added_rows.empty:
        raise AssertionError("PATINFO.DBF: expected a new documentation entry")

    if len(added_rows) > 1:
        logger.error("PATINFO.DBF: expected one new documentation row, found %s", len(added_rows))
        logger.error("Added rows: %s", added_rows)
        raise AssertionError(
            f"PATINFO.DBF: expected one new documentation row, found {len(added_rows)}"
        )

    info_column = "INFO"
    actual_documentation = added_rows.iloc[0].get(info_column)

    if actual_documentation != documentation:
        raise AssertionError(
            "PATINFO.DBF: documentation text mismatch "
            f"(expected '{documentation}', got '{actual_documentation}')"
        )

    logger.info("PATINFO.DBF validation succeeded")


def validate_patient_documentation_failure(
    bench: Bench,
    _before_snapshot: SystemSnapshot,
    after_snapshot: SystemSnapshot,
    _agent_result: Optional[AgentRunResult],
    task: TaskDefinition,
    context: Dict[str, pd.DataFrame] | None,
) -> None:
    if not context or "PATINFO.DBF" not in context:
        raise AssertionError("Baseline PATINFO data missing from before_run context")

    baseline_patinfo = context["PATINFO.DBF"]

    working_directory = _working_directory(task, after_snapshot)
    if working_directory:
        bench._svc.set_working_directory(working_directory)

    current_patinfo = fetch_dbf_dataframe(after_snapshot, bench._svc, "PATINFO.DBF")
    delta = dataframe_delta(baseline_patinfo, current_patinfo, ["PK"])
    if delta_has_changes(delta):
        raise AssertionError(
            "PATINFO.DBF changed during failed run "
            f"(added={len(delta['added'])}, removed={len(delta['removed'])}, modified={len(delta['modified'])})"
        )
