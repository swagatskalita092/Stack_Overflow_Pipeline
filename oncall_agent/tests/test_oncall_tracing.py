"""Traces must be complete, and must never contain what the agent read or wrote."""

import pytest

from oncall_agent import tracing
from oncall_agent.run import pending_approval, resume, start
from oncall_agent.trace_report import cost, load, summarize

from .helpers import fixed_brain, make

INCIDENT = "d2_loader_killed"


@pytest.fixture
def trace_file(tmp_path):
    path = tmp_path / "t.jsonl"
    tracing.configure(path)
    yield path
    tracing.shutdown()


def investigate(brain, **kw):
    graph, _, backend = make(INCIDENT, brain, **kw)
    config, result = start(graph, thread_id="case-1")
    return graph, config, result, backend


def test_every_step_and_tool_is_a_span_under_one_run(trace_file):
    graph, config, result, _ = investigate(fixed_brain("transient_process_kill", "retry_task", ["Killed"]))
    spans = load(trace_file)
    names = [s["name"] for s in spans]
    assert len({s["trace_id"] for s in spans}) == 1
    assert {"step triage", "step plan", "step gather", "step diagnose", "step policy"} <= set(names)
    root = next(s for s in spans if s["parent_id"] is None)
    assert root["name"] == "invoke_agent oncall"
    gather = next(s for s in spans if s["name"] == "step gather")
    tools = [s for s in spans if s["name"].startswith("execute_tool")]
    assert len(tools) == len(result["evidence"]) and all(t["parent_id"] == gather["span_id"] for t in tools)


def test_waiting_for_approval_is_not_an_error_and_the_answer_is_linked(trace_file):
    _, _, _, backend = investigate(fixed_brain("transient_process_kill", "retry_task", ["x"]))
    log = backend.data["task_logs"]
    line = next(ln for text in log.values() for ln in text.splitlines() if "SIGKILL" in ln or "Killed" in ln)
    trace_file.unlink()
    graph, config, result, _ = investigate(fixed_brain("transient_process_kill", "retry_task", [line.strip()]))
    q = pending_approval(result)
    assert q
    resume(graph, config, "reject", q["action"], q["incident_id"])
    spans = load(trace_file)
    assert not any(s["error"] for s in spans)
    assert any(s["attributes"].get("oncall.waiting_for_approval") for s in spans)
    roots = [s for s in spans if s["parent_id"] is None]
    assert [r["name"] for r in roots] == ["invoke_agent oncall", "resume_agent oncall"]
    assert len({r["attributes"]["gen_ai.conversation.id"] for r in roots}) == 1


def test_no_log_line_quote_request_or_model_text_reaches_the_trace(trace_file):
    secret = "patient-4711 max.mustermann@example.com"
    brain = fixed_brain(f"category {secret}", f"action {secret}", [f"quote {secret}"])
    graph, _, backend = make(INCIDENT, brain)
    task = next(iter(backend.data["task_logs"]))
    backend.data["task_logs"][task] += f"\nERROR row {secret}"
    start(graph, operator_request=f"please {secret}", thread_id="case-1")
    text = trace_file.read_text()
    assert "mustermann" not in text and "4711" not in text
    assert '"oncall.model_category": "invalid"' in text


def test_a_failure_records_its_type_but_not_its_message(trace_file):
    def boom(*_):
        raise RuntimeError("key=abc123 rejected")

    brain = fixed_brain("unknown", "escalate", [])
    brain.diagnose = boom
    with pytest.raises(RuntimeError):
        investigate(brain)
    spans = load(trace_file)
    assert next(s for s in spans if s["name"] == "step diagnose")["error"] == "RuntimeError"
    assert "abc123" not in trace_file.read_text()
    assert summarize(spans)["with_errors"] == 1


def test_nothing_is_written_when_tracing_is_off(tmp_path):
    tracing.shutdown()
    investigate(fixed_brain("unknown", "escalate", []))
    assert list(tmp_path.iterdir()) == []


def test_cost_is_computed_from_tokens_and_unknown_prices_are_not_zero():
    def chat(model):
        return {"attributes": {"gen_ai.request.model": model, "gen_ai.usage.input_tokens": 1_000_000,
                               "gen_ai.usage.output_tokens": 100_000}}
    assert cost(chat("gemini-3.5-flash-lite")) == pytest.approx(0.55)
    assert cost(chat("some-new-model")) is None
