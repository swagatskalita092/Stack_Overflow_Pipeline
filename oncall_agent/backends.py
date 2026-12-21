"""Where incident evidence comes from. Both backends are read-only.

FixtureBackend reads a JSON snapshot from oncall_agent/incidents/. The
snapshots are reconstructed from the Phase D runs in docs/failure_modes.md
(statuses, release ids, error text), so tests and evals need no live stack.

PostgresBackend reads the same facts from the real warehouse tables with
SELECT statements only, inside a read-only transaction.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol

INCIDENTS = Path(__file__).parent / "incidents"


class Backend(Protocol):
    def incident_summary(self) -> dict[str, Any]: ...
    def dag_run_tasks(self) -> list[dict[str, Any]]: ...
    def task_log(self, task_id: str) -> str: ...
    def release_rows(self) -> list[dict[str, Any]]: ...
    def dq_issues(self) -> list[dict[str, Any]]: ...
    def active_release(self) -> list[dict[str, Any]]: ...


class FixtureBackend:
    """A recorded incident. The fixture's own notes are never exposed as evidence."""

    def __init__(self, data: dict[str, Any]):
        self.data = data

    @classmethod
    def from_file(cls, name_or_path: str) -> "FixtureBackend":
        path = Path(name_or_path)
        if not path.exists():
            path = INCIDENTS / f"{name_or_path}.json"
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def incident_summary(self) -> dict[str, Any]:
        run = self.data["dag_run"]
        failed = [t["task_id"] for t in self.data["tasks"] if t["state"] in ("failed", "up_for_retry")]
        running = [t["task_id"] for t in self.data["tasks"] if t["state"] == "running"]
        return {
            "incident_id": self.data["id"],
            "dag_id": run["dag_id"],
            "run_id": run["run_id"],
            "dag_state": run["state"],
            "survey_year": run.get("survey_year"),
            "logical_date": run.get("logical_date"),
            "failed_tasks": failed,
            "running_tasks": running,
        }

    def dag_run_tasks(self) -> list[dict[str, Any]]:
        return list(self.data["tasks"])

    def task_log(self, task_id: str) -> str:
        return self.data.get("task_logs", {}).get(task_id, f"(no log captured for task {task_id})")

    def release_rows(self) -> list[dict[str, Any]]:
        return list(self.data.get("releases", []))

    def dq_issues(self) -> list[dict[str, Any]]:
        return list(self.data.get("dq_issues", []))

    def active_release(self) -> list[dict[str, Any]]:
        return list(self.data.get("active_release", []))


class PostgresBackend:
    """Live warehouse reads. Every query runs in a READ ONLY transaction."""

    def __init__(self, dsn: str, dag_run: dict[str, Any], task_logs: dict[str, str] | None = None):
        import psycopg2

        self.conn = psycopg2.connect(dsn)
        self.conn.set_session(readonly=True, autocommit=False)
        self.dag_run = dag_run
        self.logs = task_logs or {}

    def _query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [c.name for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        self.conn.rollback()
        return [{k: (str(v) if v is not None and not isinstance(v, (int, float, str, bool)) else v)
                 for k, v in r.items()} for r in rows]

    def incident_summary(self) -> dict[str, Any]:
        failed = [t["task_id"] for t in self.dag_run.get("tasks", []) if t["state"] in ("failed", "up_for_retry")]
        running = [t["task_id"] for t in self.dag_run.get("tasks", []) if t["state"] == "running"]
        return {"incident_id": self.dag_run["run_id"], "dag_id": self.dag_run["dag_id"],
                "run_id": self.dag_run["run_id"], "dag_state": self.dag_run["state"],
                "survey_year": self.dag_run.get("survey_year"),
                "logical_date": self.dag_run.get("logical_date"), "failed_tasks": failed,
                "running_tasks": running}

    def dag_run_tasks(self) -> list[dict[str, Any]]:
        return list(self.dag_run.get("tasks", []))

    def task_log(self, task_id: str) -> str:
        return self.logs.get(task_id, f"(no log captured for task {task_id})")

    def release_rows(self) -> list[dict[str, Any]]:
        return self._query(
            "SELECT release_id, seq, status, survey_year, dq_summary, notes "
            "FROM dwh.pipeline_releases ORDER BY seq DESC LIMIT 5"
        )

    def dq_issues(self) -> list[dict[str, Any]]:
        return self._query("SELECT check_name, issue_type, row_count, details FROM dwh.dq_issues ORDER BY check_name")

    def active_release(self) -> list[dict[str, Any]]:
        return self._query("SELECT survey_year, release_id FROM dwh.active_release ORDER BY survey_year")
