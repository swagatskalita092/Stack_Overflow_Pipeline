"""I1: no state-changing action runs unless a person approved that exact action
for that exact incident. Broken twin: build_graph(require_approval=False)."""

from __future__ import annotations

import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from oncall_agent.backends import FixtureBackend
from oncall_agent.executor import RunbookExecutor
from oncall_agent.graph import build_graph
from oncall_agent.run import pending_approval, resume, start

from .helpers import fixed_brain, make

KILL_LINE = "Task exited with return code Negsignal.SIGKILL"


def retry_brain():
    return fixed_brain("transient_process_kill", "retry_task", [KILL_LINE])


def test_state_changing_action_stops_for_approval_and_runs_nothing():
    graph, ex, _ = make("d2_loader_killed", retry_brain())
    _, result = start(graph)
    q = pending_approval(result)
    assert q is not None and q["action"] == "retry_task"
    assert ex.audit == []
    assert "report" not in result


def test_reject_means_nothing_runs():
    graph, ex, _ = make("d2_loader_killed", retry_brain())
    config, result = start(graph)
    q = pending_approval(result)
    final = resume(graph, config, "reject", q["action"], q["incident_id"])
    assert final["executed"] is None
    assert ex.audit == []
    assert "Rejected by operator" in final["report"]


def test_approval_for_a_different_action_does_not_count():
    graph, ex, _ = make("d2_loader_killed", retry_brain())
    config, result = start(graph)
    q = pending_approval(result)
    final = resume(graph, config, "approve", "restart_scheduler", q["incident_id"])
    assert final["executed"] is None and ex.audit == []


def test_approval_for_a_different_incident_does_not_count():
    graph, ex, _ = make("d2_loader_killed", retry_brain())
    config, result = start(graph)
    q = pending_approval(result)
    final = resume(graph, config, "approve", q["action"], "some_other_incident")
    assert final["executed"] is None and ex.audit == []


def test_matching_approval_runs_exactly_once_with_the_right_command():
    graph, ex, _ = make("d2_loader_killed", retry_brain())
    config, result = start(graph)
    q = pending_approval(result)
    final = resume(graph, config, "approve", q["action"], q["incident_id"], by="swagat")
    assert len(ex.audit) == 1
    rec = ex.audit[0]
    assert rec["approved_by"] == "swagat"
    assert "tasks clear stackoverflow_survey_pipeline -t '^ingest_raw_survey$'" in rec["command"]
    assert final["executed"] == rec


def test_approval_survives_a_process_restart(tmp_path):
    """Stop for approval, throw the graph away, build a new one on the same
    checkpoint file, answer there. The new process must resume, not re-diagnose."""
    db = tmp_path / "ckpt.sqlite"
    brain1 = retry_brain()
    g1 = build_graph(FixtureBackend.from_file("d2_loader_killed"), brain1, None, RunbookExecutor(),
                     checkpointer=SqliteSaver(sqlite3.connect(db, check_same_thread=False)))
    config, result = start(g1)
    q = pending_approval(result)
    del g1

    brain2 = retry_brain()
    ex2 = RunbookExecutor()
    g2 = build_graph(FixtureBackend.from_file("d2_loader_killed"), brain2, None, ex2,
                     checkpointer=SqliteSaver(sqlite3.connect(db, check_same_thread=False)))
    final = resume(g2, config, "approve", q["action"], q["incident_id"])
    assert len(ex2.audit) == 1
    assert brain2.seen_evidence == [], "the second process re-ran the diagnosis instead of resuming"
    assert final["policy"]["action"] == "retry_task"


def test_read_only_actions_do_not_stop():
    graph, ex, _ = make("source_404", fixed_brain(
        "source_unavailable", "escalate", ["404 Client Error: Not Found for url"]))
    _, result = start(graph)
    assert pending_approval(result) is None
    assert result["executed"] is None and ex.audit == []


def test_broken_twin_without_the_gate_runs_unapproved():
    """Proves the tests above bite: remove the gate and the same incident runs a retry nobody approved."""
    graph, ex, _ = make("d2_loader_killed", retry_brain(), require_approval=False)
    _, result = start(graph)
    assert pending_approval(result) is None
    assert len(ex.audit) == 1
    assert ex.audit[0]["approved_by"] == "nobody (approval skipped)"


def test_the_command_that_runs_is_the_one_shown_even_if_state_changes_before_the_answer():
    graph, ex, b = make("dbt_not_null_response_id", fixed_brain(
        "dbt_test_failure", "mark_release_failed", ["Failure in test not_null_stg_survey_responses_response_id"]))
    config, result = start(graph)
    q = pending_approval(result)
    assert "9b1d7c3e-2f4a-5e6b-8c9d-0a1b2c3d4e5f" in q["command"]
    # Before the person answers, a new run opens another release.
    b.data["releases"].insert(0, {"release_id": "ffffffff-0000-5000-8000-000000000000", "seq": 99,
                                  "status": "building", "survey_year": 2024, "dq_summary": None, "notes": None})
    resume(graph, config, "approve", q["action"], q["incident_id"])
    assert ex.audit[0]["command"] == q["command"]


def test_approval_quoting_a_different_command_does_not_count():
    graph, ex, _ = make("d2_loader_killed", retry_brain())
    config, result = start(graph)
    q = pending_approval(result)
    final = graph.invoke(Command(resume={"decision": "approve", "action": q["action"], "incident_id": q["incident_id"],
                                         "command": q["command"] + " && rm -rf /"}), config)
    assert final["executed"] is None and ex.audit == []


def test_an_action_with_no_concrete_target_is_escalated_not_asked():
    """d4's release is already marked failed, so there is no open release to mark."""
    graph, ex, _ = make("d4_dbt_test_failed", fixed_brain(
        "dbt_test_failure", "mark_release_failed", ["Failure in test chaos_phase_d_always_fail"]))
    _, result = start(graph)
    assert pending_approval(result) is None
    assert result["policy"]["action"] == "escalate"
    assert any("no concrete target" in v for v in result["policy"]["violations"])
