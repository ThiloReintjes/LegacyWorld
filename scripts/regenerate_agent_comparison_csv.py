#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# Add src to path to import bench_core modules
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_core.reporting import write_agent_comparison_csv


def _load_run_summaries(run_dir: Path) -> list[dict]:
    summaries: list[dict] = []
    for summary_path in sorted(run_dir.glob("agent_*/run_summary.json")):
        with summary_path.open("r", encoding="utf-8") as handle:
            summaries.append(json.load(handle))
    return summaries


def _infer_timestamp(run_dir: Path, override: str | None) -> str:
    if override:
        return override
    if run_dir.name.startswith("run_") and len(run_dir.name) > 4:
        return run_dir.name[4:]
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate agent_comparison_*.csv for a benchmark run.",
    )
    parser.add_argument(
        "run_dir",
        help="Path to the run directory (e.g. bench_results/run_20260126T190513Z)",
    )
    parser.add_argument(
        "--timestamp",
        default=None,
        help="Override timestamp used in CSV filename (default: from run_XXXX dir name)",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory to write the CSV (default: run_dir)",
    )
    args = parser.parse_args()

    run_dir = Path(args.run_dir)
    if not run_dir.exists():
        raise SystemExit(f"Run directory not found: {run_dir}")

    run_summaries = _load_run_summaries(run_dir)
    if not run_summaries:
        raise SystemExit(f"No run_summary.json files found under: {run_dir}")

    timestamp = _infer_timestamp(run_dir, args.timestamp)
    output_dir = Path(args.output_dir) if args.output_dir else run_dir

    csv_path = write_agent_comparison_csv(run_summaries, timestamp, output_dir)
    print(f"Wrote: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
