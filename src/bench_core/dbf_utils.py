from __future__ import annotations

import tempfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
import requests
from dbfread import DBF

from .service_client import BenchSvcClient, SystemSnapshot


def _get_file_bytes(client: BenchSvcClient, relative_path: str) -> bytes:
    try:
        content = client.fetch_file(relative_path)
    except requests.HTTPError as exc:  # pragma: no cover - defensive
        response = exc.response
        if response is not None and response.status_code == 404:
            raise FileNotFoundError(relative_path) from exc
        raise

    return content


def _gather_related_files(client: BenchSvcClient, relative_path: str) -> Dict[str, bytes]:
    files: Dict[str, bytes] = {}
    primary_name = Path(relative_path).name
    files[primary_name] = _get_file_bytes(client, relative_path)

    if primary_name.lower().endswith(".dbf"):
        stem = Path(relative_path)
        for suffix in (".fpt", ".FPT", ".dbt", ".DBT"):
            candidate_path = str(stem.with_suffix(suffix))
            if candidate_path == relative_path:
                continue
            try:
                memo_bytes = _get_file_bytes(client, candidate_path)
            except FileNotFoundError:
                continue
            else:
                files[Path(candidate_path).name] = memo_bytes
                break

    return files


def fetch_dbf_dataframe(
    snapshot: SystemSnapshot,
    client: BenchSvcClient,
    relative_path: str,
    *,
    encoding: str = "cp1252",
) -> pd.DataFrame:
    files = _gather_related_files(client, relative_path)
    primary_name = Path(relative_path).name

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir_path = Path(tmpdir)
        for name, content in files.items():
            (tmpdir_path / name).write_bytes(content)

        table = DBF(
            str(tmpdir_path / primary_name),
            load=True,
            encoding=encoding,
            ignore_missing_memofile=True,
        )
        records = [dict(record) for record in table]

    if not records:
        return pd.DataFrame(columns=table.field_names)

    frame = pd.DataFrame(records)
    return frame.reindex(columns=table.field_names)


def dataframe_delta(
    before: pd.DataFrame,
    after: pd.DataFrame,
    key_columns: Sequence[str],
) -> Dict[str, Any]:
    if not key_columns:
        raise ValueError("key_columns must not be empty")

    before_keys = before.groupby(list(key_columns), dropna=False).size().rename("count_before")
    after_keys = after.groupby(list(key_columns), dropna=False).size().rename("count_after")
    summary = pd.concat([before_keys, after_keys], axis=1).fillna(0)
    summary["count_before"] = summary["count_before"].astype(int)
    summary["count_after"] = summary["count_after"].astype(int)
    summary["delta"] = summary["count_after"] - summary["count_before"]

    def _rows_for_keys(frame: pd.DataFrame, keys: Iterable[Any]) -> pd.DataFrame:
        if frame.empty:
            return frame.copy()

        index_frame = frame.set_index(list(key_columns))
        try:
            selected = index_frame.loc[list(keys)]
        except KeyError:
            return frame.iloc[0:0].copy()

        if isinstance(selected, pd.Series):
            selected = selected.to_frame().T
        return selected.reset_index()

    added_keys = summary[summary["delta"] > 0].index.tolist()
    removed_keys = summary[summary["delta"] < 0].index.tolist()

    added_rows = _rows_for_keys(after, added_keys)
    removed_rows = _rows_for_keys(before, removed_keys)

    modified: List[Dict[str, Any]] = []
    if not before.empty and not after.empty:
        common_keys = summary[summary["delta"] == 0].index.tolist()
        if common_keys:
            before_indexed = before.set_index(list(key_columns))
            after_indexed = after.set_index(list(key_columns))

            for key in common_keys:
                try:
                    before_rows = before_indexed.loc[key]
                    after_rows = after_indexed.loc[key]
                except KeyError:
                    continue

                if isinstance(before_rows, pd.Series):
                    before_rows = before_rows.to_frame().T
                if isinstance(after_rows, pd.Series):
                    after_rows = after_rows.to_frame().T

                if len(before_rows) != len(after_rows):
                    continue

                for idx in range(len(after_rows)):
                    before_row = before_rows.iloc[idx]
                    after_row = after_rows.iloc[idx]
                    if not after_row.equals(before_row):
                        modified.append(
                            {
                                "key": key if isinstance(key, tuple) else (key,),
                                "before": before_row.to_dict(),
                                "after": after_row.to_dict(),
                            }
                        )

    return {
        "summary": summary.reset_index(),
        "added": added_rows.reset_index(drop=True),
        "removed": removed_rows.reset_index(drop=True),
        "modified": modified,
    }


def delta_has_changes(delta: Dict[str, Any]) -> bool:
    return (
        not delta["added"].empty
        or not delta["removed"].empty
        or bool(delta["modified"])
    )
