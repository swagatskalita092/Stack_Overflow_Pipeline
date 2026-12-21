"""What an approved action turns into.

In this phase the agent does not reach into a running stack (see the
non-goals in docs/oncall_agent/DESIGN.md). An approved action becomes the
exact operator command plus an audit record. The approval gate is what is
being proven; wiring the commands to the Airflow REST API is a later step.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

DAG_ID = "stackoverflow_survey_pipeline"


class RunbookExecutor:
    def __init__(self) -> None:
        self.audit: list[dict[str, Any]] = []

    def command_for(self, action: str, summary: dict[str, Any], releases: list[dict[str, Any]]) -> str:
        task = (summary.get("failed_tasks") or ["<task_id>"])[0]
        day = summary.get("logical_date") or "<logical_date>"
        open_rel = next((r["release_id"] for r in releases
                         if r.get("status") in ("building", "candidate_ready", "candidate_ready_unchanged_source")),
                        "<release_id>")
        if action == "retry_task":
            # Airflow 2.8 CLI: clear this task and its downstream for this run's logical date.
            return (f"docker compose exec airflow-scheduler airflow tasks clear {DAG_ID} "
                    f"-t '^{task}$' -s '{day}' -e '{day}' -d -y")
        if action == "restart_scheduler":
            return "docker compose up -d postgres && docker compose up -d airflow-scheduler"
        if action == "mark_release_failed":
            return ("docker compose exec airflow-scheduler python -c "
                    f"\"import sys; sys.path.insert(0, '/opt/airflow/scripts'); from release import mark_failed; "
                    f"mark_failed('{open_rel}', 'on-call agent: approved by operator')\"")
        raise ValueError(f"{action!r} is not a state-changing action")

    def run(self, action: str, incident_id: str, command: str, approved_by: str) -> dict[str, Any]:
        """Record the command that was shown in the approval question, unchanged."""
        record = {
            "action": action,
            "incident_id": incident_id,
            "command": command,
            "approved_by": approved_by,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.audit.append(record)
        return record
