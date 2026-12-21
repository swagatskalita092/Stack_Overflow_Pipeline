"""Read-only evidence tools the model may call. None of them write."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from .backends import Backend


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: dict[str, str]  # arg name -> description
    run: Callable[[Backend, dict[str, Any]], str]


def _rows(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "(no rows)"
    return "\n".join(json.dumps(r, default=str, ensure_ascii=False) for r in rows)


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in [
        ToolSpec(
            "dag_run_tasks",
            "State and try number of every task in this DAG run.",
            {},
            lambda b, a: _rows(b.dag_run_tasks()),
        ),
        ToolSpec(
            "task_log",
            "The captured log of one task in this DAG run. Use it for any failed task.",
            {"task_id": "The Airflow task_id, for example dbt_test_models."},
            lambda b, a: b.task_log(str(a.get("task_id", ""))),
        ),
        ToolSpec(
            "release_rows",
            "The latest rows of dwh.pipeline_releases: release_id, seq, status, dq_summary, notes.",
            {},
            lambda b, a: _rows(b.release_rows()),
        ),
        ToolSpec(
            "dq_issues",
            "Rows of dwh.dq_issues from the last data-quality run: check_name, issue_type, row_count, details.",
            {},
            lambda b, a: _rows(b.dq_issues()),
        ),
        ToolSpec(
            "active_release",
            "Which release_id is live for each survey year (dwh.active_release).",
            {},
            lambda b, a: _rows(b.active_release()),
        ),
    ]
}


def run_tool(backend: Backend, name: str, args: dict[str, Any]) -> str:
    if name not in TOOLS:
        return f"(unknown tool {name!r}; available: {', '.join(TOOLS)})"
    return TOOLS[name].run(backend, args)
