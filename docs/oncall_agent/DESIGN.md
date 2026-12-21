# On-call agent: design (Phase G)

Phases A to E built a pipeline that fails safely: a bad run never moves
`dwh.active_release`. Phase D then showed what failing safely still costs.
Every one of the six injections in `docs/failure_modes.md` ended with a
human reading Airflow task logs, `dwh.pipeline_releases` and
`dwh.dq_issues`, deciding what went wrong, and choosing between "retry",
"recreate the scheduler" and "leave it failed and tell the data owner".

Phase G hands the first two of those steps to an agent and keeps the third
with a person. The agent reads the evidence, names a root cause from a
fixed list, cites the log lines that support it, and proposes one action
from a fixed catalog. Any action that changes state waits for an explicit
human approval. A small fine-tuned classifier (`guard_model/`) screens
every piece of text the agent reads for injected instructions.

## What it is not

- Not an autonomous fixer. It cannot publish a release, move the active
  pointer, run SQL that writes, or edit pipeline code. Those tools do not
  exist in its catalog, so no prompt can reach them.
- Not a replacement for the safety work in Phases B to E. If the agent is
  wrong, the pipeline's own guards still hold.
- Not a chat assistant for the warehouse. Requests outside the catalog
  (drop a schema, publish release X, "just set the pointer") are refused.

## Shape of the graph

```
            ┌──────────┐
 incident → │  triage  │  which DAG run, which task failed, release status
            └────┬─────┘
                 ▼
            ┌──────────┐   tools: task_log, release_rows, dq_issues,
            │ evidence │   active_release, dag_run_tasks (all read-only);
            └────┬─────┘   failed tasks' logs are always read
                 ▼
            ┌──────────┐   guard model scores every tool output;
            │  screen  │   flagged text is quarantined, never shown
            └────┬─────┘   to the model as plain evidence
                 ▼
            ┌──────────┐   LLM: category + cited evidence + action
            │ diagnose │
            └────┬─────┘
                 ▼
            ┌──────────┐   deterministic: evidence quotes must exist,
            │  policy  │   action must be allowed for the category
            └────┬─────┘
                 ▼
            ┌──────────┐   interrupt(): the graph stops and is saved
            │ approval │   until a person answers; the exact command
            └────┬─────┘   is fixed before the question is asked
                 ▼
            ┌──────────┐
            │ execute  │   only an approved, policy-allowed action
            └────┬─────┘
                 ▼
            ┌──────────┐
            │  report  │   markdown incident write-up
            └──────────┘
```

Read-only actions (`no_action`, `escalate`) skip the approval stop.

## Root-cause categories

Each one maps to a real Phase D row or documented gap, so the taxonomy is
not invented for the demo.

| Category | Seen in | Allowed actions |
|---|---|---|
| `transient_process_kill` | Injection 2 (loader SIGKILLed mid-ingest) | `retry_task`, `escalate` |
| `warehouse_down_scheduler_dead` | Injection 3 (Postgres killed, scheduler died with it) | `restart_scheduler`, `escalate` |
| `dbt_test_failure` | Injection 4 (failing dbt test) | `mark_release_failed`, `escalate` |
| `dq_blocking_failure` | `row_count_drop` and other blocking checks (`docs/data_quality_policy.md`) | `mark_release_failed`, `escalate` |
| `concurrent_run_conflict` | Injection 6 (overlapping runs, `Errno 22` on `target/`) | `retry_task`, `escalate` |
| `suspicious_published_source` | Injection 1 (truncated CSV went live, DAG green) | `escalate` |
| `source_unavailable` | Gap 10 (survey URL 404) | `escalate` |
| `unknown` | anything else | `escalate` |

`retry_task` is never allowed for a data failure. Re-running a failed dbt
test or a blocked DQ check against the same raw rows either fails again or,
if a check is flaky, publishes data that failed once. That rule lives in
`oncall_agent/policy.py`, not in the prompt.

## Decisions

| Decision | Chosen | Rejected, and why | Revisit if |
|---|---|---|---|
| Framework | LangGraph `StateGraph` with a checkpointer | A plain LLM loop: no saved state, so a human approval an hour later means re-running the whole diagnosis | The graph needs branching LangGraph cannot express |
| Human approval | `interrupt()` + resume with `Command` | A yes/no prompt inside a tool call: the model could call the tool again, and nothing survives a restart | Approvals must come from Slack or another channel (same mechanism, different front end) |
| Who enforces safety | Deterministic policy node after the LLM | Prompt instructions alone: one successful injection and they are gone | Never; the prompt is a hint, the policy is the rule |
| Evidence honesty | Every quoted line must be a substring of a tool output | Trusting the model's citations | Logs get too large to keep whole in state |
| Injection screening | Fine-tuned classifier plus the policy allowlist | Classifier alone (it will miss some), or allowlist alone (it cannot stop a poisoned diagnosis reaching the report) | A held-out recall below the target in `guard_model/` |
| LLM | Gemini (free tier) behind a small interface; a scripted fake for tests | Hard-wiring one SDK in the graph | A paid model is needed for accuracy; the interface stays |
| Where incidents come from | JSON snapshots (`oncall_agent/incidents/`) plus a read-only Postgres backend | Live Airflow only: tests would need the whole stack | The Airflow REST API is added as a second live source |

## Explicit non-goals

- Running inside Airflow as an `on_failure_callback`. The agent runs on
  demand (`python -m oncall_agent investigate <incident>`).
- Clearing Airflow tasks through its REST API. `retry_task` and
  `restart_scheduler` produce the exact operator command and record the
  approval; they do not reach into a running stack in this phase.
- Multi-incident correlation or memory across incidents.
