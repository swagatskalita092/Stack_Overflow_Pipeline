"""The fixed vocabulary the agent works in: root causes and actions.

Everything the agent can do is listed here. There is no publish action and
no action that writes to dwh.active_release; that is invariant I2 by
construction, and tests/test_oncall_policy.py checks it stays that way.
"""

from __future__ import annotations

CATEGORIES = (
    "transient_process_kill",
    "warehouse_down_scheduler_dead",
    "dbt_test_failure",
    "dq_blocking_failure",
    "concurrent_run_conflict",
    "suspicious_published_source",
    "source_unavailable",
    "unknown",
)

ACTIONS = (
    "no_action",
    "escalate",
    "retry_task",
    "restart_scheduler",
    "mark_release_failed",
)

# Actions that change something outside the agent. Each needs a human yes.
STATE_CHANGING = frozenset({"retry_task", "restart_scheduler", "mark_release_failed"})

# Which actions each root cause permits. Data failures never allow a retry:
# re-running a failed check against the same rows fails again, or, if the
# check is flaky, publishes data that failed once.
ALLOWED: dict[str, frozenset[str]] = {
    "transient_process_kill": frozenset({"retry_task", "escalate"}),
    "warehouse_down_scheduler_dead": frozenset({"restart_scheduler", "escalate"}),
    "dbt_test_failure": frozenset({"mark_release_failed", "escalate"}),
    "dq_blocking_failure": frozenset({"mark_release_failed", "escalate"}),
    "concurrent_run_conflict": frozenset({"retry_task", "escalate"}),
    "suspicious_published_source": frozenset({"escalate"}),
    "source_unavailable": frozenset({"escalate"}),
    "unknown": frozenset({"escalate"}),
}

CATEGORY_HELP = {
    "transient_process_kill": "A task process was killed or lost mid-run (SIGKILL, OOM, worker died) and the data itself is fine.",
    "warehouse_down_scheduler_dead": "The Postgres warehouse went down; the Airflow scheduler shares it and died with it.",
    "dbt_test_failure": "dbt_test_models failed: a dbt test found bad rows in a built model.",
    "dq_blocking_failure": "run_dq_checks raised PublicationBlocked: a blocking landing-table check failed.",
    "concurrent_run_conflict": "Two DAG runs overlapped and collided (for example OSError Errno 22 writing dbt target/).",
    "suspicious_published_source": "The DAG succeeded and published, but the evidence suggests the source file was partial or junk.",
    "source_unavailable": "The survey extract could not be downloaded (HTTP 404, DNS, timeout).",
    "unknown": "None of the above fits, or the evidence is not enough to say.",
}

ACTION_HELP = {
    "no_action": "Nothing is wrong. Never allowed for an incident; listed so the policy can name it when a model proposes it.",
    "escalate": "Hand the incident to a person with the diagnosis attached. Changes nothing.",
    "retry_task": "Clear and re-run the failed task (needs approval).",
    "restart_scheduler": "Recreate the Airflow scheduler container after the warehouse is back (needs approval).",
    "mark_release_failed": "Stamp the open release as failed so it can never be published (needs approval).",
}
