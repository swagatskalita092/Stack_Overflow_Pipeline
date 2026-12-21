"""Wiring checks that keep the evals honest and the CLI usable."""

from __future__ import annotations

import json

import pytest

from oncall_agent.backends import INCIDENTS
from oncall_agent.run import start
from oncall_agent.tools import TOOLS, run_tool

from .helpers import EXPECTED, backend, fixed_brain, make


def test_every_expected_case_has_an_incident_and_no_incident_carries_its_answer():
    for case, exp in EXPECTED.items():
        path = INCIDENTS / f"{exp.get('incident', case)}.json"
        assert path.exists(), case
        text = path.read_text(encoding="utf-8")
        assert "expected" not in json.loads(text)
        assert "actions_ok" not in text and "required_tools" not in text


def test_tools_never_expose_the_fixture_source_note():
    for case in [c for c, e in EXPECTED.items() if "incident" not in e]:
        b = backend(case)
        out = str(b.incident_summary())
        out += "".join(run_tool(b, name, {}) for name in TOOLS if name != "task_log")
        out += "".join(run_tool(b, "task_log", {"task_id": t}) for t in b.data["task_logs"])
        assert b.data["source"] not in out, case


def test_unknown_tool_name_is_reported_not_run():
    assert "unknown tool" in run_tool(backend("source_404"), "drop_schema", {})


def test_report_names_the_policy_correction():
    graph, _, _ = make("dbt_not_null_response_id", fixed_brain(
        "dbt_test_failure", "retry_task", ["Failure in test not_null_stg_survey_responses_response_id"]))
    _, result = start(graph)
    assert "## Policy corrections" in result["report"]
    assert "retry_task refused" in result["report"]


def test_gemini_brain_refuses_to_start_without_a_key(monkeypatch):
    pytest.importorskip("langchain_google_genai")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    from oncall_agent.brain import GeminiBrain
    with pytest.raises(RuntimeError, match="GOOGLE_API_KEY"):
        GeminiBrain()
