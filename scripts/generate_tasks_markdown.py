from __future__ import annotations

import argparse
import ast
import inspect
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class LoadedTask:
    id: str
    name: str
    software: str
    description: str
    verification_explanation: str
    verified_by: str
    source_file: Path


def _repo_root() -> Path:
    # scripts/generate_tasks_markdown.py -> repo root
    return Path(__file__).resolve().parents[1]


def _clean_text(text: object) -> str:
    if text is None:
        return ""
    if not isinstance(text, str):
        return str(text)
    cleaned = inspect.cleandoc(text)
    return cleaned.strip()


def _md_escape_summary(text: str) -> str:
    # Keep <summary> safe from accidental tag injection. We keep this minimal.
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _anchor_for_task_id(task_id: str) -> str:
    # Conservative anchor: keep alnum, convert the rest to '-'
    out = []
    for ch in task_id.lower():
        if ch.isalnum():
            out.append(ch)
        else:
            out.append("-")
    anchor = "".join(out).strip("-")
    return f"task-{anchor}" if anchor else "task"


def _eval_str_expr(node: ast.AST, bindings: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return bindings.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _eval_str_expr(node.left, bindings)
        right = _eval_str_expr(node.right, bindings)
        if left is None or right is None:
            return None
        return left + right
    if isinstance(node, ast.JoinedStr):
        # Best-effort: only support pure literal f-strings.
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                return None
        return "".join(parts)
    return None


def _extract_loaded_task(task_file: Path) -> tuple[LoadedTask | None, str | None]:
    """
    Parse a task module statically (no imports/execution) and extract:
      - id, name, software
      - description, verification_explanation, verified_by
    """
    try:
        source = task_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(task_file))
    except Exception as exc:
        return None, f"{task_file}: failed to parse python file: {exc}"

    bindings: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            value = _eval_str_expr(stmt.value, bindings)
            if value is not None:
                bindings[stmt.targets[0].id] = value

    create_task_fn: ast.FunctionDef | None = None
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef) and stmt.name == "create_task":
            create_task_fn = stmt
            break

    if create_task_fn is None:
        return None, None

    return_call: ast.Call | None = None
    for stmt in ast.walk(create_task_fn):
        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Call):
            return_call = stmt.value
            break

    if return_call is None:
        return None, f"{task_file}: create_task() has no return call"

    # We expect TaskDefinition(...) call, but don't hard-fail if the callee name differs.
    kwargs: dict[str, ast.AST] = {kw.arg: kw.value for kw in return_call.keywords if kw.arg is not None}

    required = ["id", "name", "software", "description", "verification_explanation", "verified_by"]
    extracted: dict[str, str] = {}
    for key in required:
        if key not in kwargs:
            return None, f"{task_file}: missing TaskDefinition keyword argument '{key}'"
        raw = _eval_str_expr(kwargs[key], bindings)
        if raw is None:
            return None, f"{task_file}: could not statically resolve '{key}'"
        extracted[key] = _clean_text(raw)

    return (
        LoadedTask(
            id=extracted["id"],
            name=extracted["name"],
            software=extracted["software"],
            description=extracted["description"],
            verification_explanation=extracted["verification_explanation"],
            verified_by=extracted["verified_by"],
            source_file=task_file,
        ),
        None,
    )


def _load_tasks(tasks_dir: Path) -> tuple[list[LoadedTask], list[str]]:
    tasks: list[LoadedTask] = []
    errors: list[str] = []

    for task_file in sorted(tasks_dir.rglob("task_*.py")):
        task, err = _extract_loaded_task(task_file)
        if err:
            errors.append(err)
            continue
        if task is not None:
            tasks.append(task)

    tasks.sort(key=lambda t: (t.software.lower(), t.name.lower(), t.id.lower()))
    return tasks, errors


def _write_md(
    *,
    output_file: Path,
    tasks: Iterable[LoadedTask],
    errors: list[str],
    tasks_dir: Path,
    include_source: bool,
) -> None:
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    tasks = list(tasks)

    lines: list[str] = []
    lines.append("## Task catalog")
    lines.append("")
    lines.append(f"_Generated: `{generated_at}`_  ")
    lines.append(f"_Tasks directory: `{tasks_dir}`_  ")
    lines.append(f"_Total tasks: **{len(tasks)}**_")
    lines.append("")

    if errors:
        lines.append("### Load warnings")
        lines.append("")
        lines.append("The following task files could not be loaded cleanly:")
        lines.append("")
        for err in errors:
            lines.append(f"- `{err}`")
        lines.append("")

    lines.append("### Tasks")
    lines.append("")
    for task in tasks:
        anchor = _anchor_for_task_id(task.id)
        summary = _md_escape_summary(f"{task.name} — {task.software} ({task.id})")

        lines.append(f'<a id="{anchor}"></a>')
        lines.append("<details>")
        lines.append(f"<summary><strong>{summary}</strong></summary>")
        lines.append("")
        lines.append(f"**Name**: {task.name}")
        lines.append("")
        lines.append(f"**Software**: {task.software}")
        lines.append("")
        lines.append("**Description**")
        lines.append("")
        lines.append(task.description or "_(empty)_")
        lines.append("")
        lines.append("**Verification explanation**")
        lines.append("")
        lines.append(task.verification_explanation or "_(empty)_")
        lines.append("")
        lines.append("**Verified by**")
        lines.append("")
        lines.append(task.verified_by or "_(empty)_")
        lines.append("")
        if include_source:
            rel_source = (
                task.source_file.relative_to(_repo_root())
                if task.source_file.is_absolute()
                else task.source_file
            )
            lines.append(f"**Source**: `{rel_source.as_posix()}`")
            lines.append("")
        lines.append("</details>")
        lines.append("")

    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    repo_root = _repo_root()

    parser = argparse.ArgumentParser(
        description="Generate a markdown catalog of all tasks in tasks/**/task_*.py",
    )
    parser.add_argument(
        "--tasks-dir",
        type=Path,
        default=repo_root / "tasks",
        help="Path to the tasks directory (default: <repo>/tasks)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "TASKS.md",
        help="Markdown output file (default: <repo>/TASKS.md)",
    )
    parser.add_argument(
        "--include-source",
        action="store_true",
        help="Include the originating task file path for each task",
    )
    args = parser.parse_args()

    tasks_dir: Path = args.tasks_dir
    output_file: Path = args.output
    include_source: bool = args.include_source

    if not tasks_dir.exists():
        raise SystemExit(f"tasks dir does not exist: {tasks_dir}")

    tasks, errors = _load_tasks(tasks_dir)
    _write_md(
        output_file=output_file,
        tasks=tasks,
        errors=errors,
        tasks_dir=tasks_dir,
        include_source=include_source,
    )

    print(f"Wrote {len(tasks)} task(s) to {output_file}")
    if errors:
        print(f"Warnings: {len(errors)} file(s) had issues while loading")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


