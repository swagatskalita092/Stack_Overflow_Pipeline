"""LangSmith must stay off unless asked, and must not receive what it was not given."""

import json
from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest
from langsmith import Client
from langsmith.utils import get_env_var

from oncall_agent import langsmith_tracing as ls
from oncall_agent import run as run_mod
from oncall_agent.evals import langsmith_experiment as exp
from oncall_agent.evals.run_evals import is_temporary
from oncall_agent.run import start

from .helpers import fixed_brain, make

INCIDENT = "d2_loader_killed"
PERSON = "patient-4711"


class Sent:
    """Stands in for the network and keeps every request body."""

    def __init__(self):
        self.session = MagicMock()
        self.session.request.return_value = MagicMock(status_code=200, headers={}, json=lambda: {})

    @property
    def text(self) -> str:
        return "\n".join(
            str(c.kwargs.get("data") or c.kwargs.get("json") or "") for c in self.session.request.call_args_list)


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "test")
    yield Sent()
    ls._client = None


def use(sent, text):
    ls.configure(client=ls.make_client(text, api_url="http://unused.test", session=sent.session,
                                       auto_batch_tracing=False, info={}))


def investigate(brain=None, request=None, edit=None):
    graph, _, backend = make(INCIDENT, brain or fixed_brain("transient_process_kill", "retry_task", ["Killed"]))
    for task in backend.data["task_logs"]:
        backend.data["task_logs"][task] += f"\n{edit or ''}"
    return start(graph, operator_request=request)[1]


@pytest.fixture
def env_switched_on(monkeypatch, sent):
    """LANGSMITH_TRACING=true, with LangSmith's own default client replaced by ours."""
    client = Client(api_url="http://unused.test", session=sent.session, auto_batch_tracing=False, info={})
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setattr("langchain_core.tracers.langchain.get_client", lambda: client)
    get_env_var.cache_clear()  # LangSmith remembers the environment
    yield
    monkeypatch.undo()
    get_env_var.cache_clear()


def test_the_environment_variable_alone_sends_nothing(sent, env_switched_on):
    investigate(edit=PERSON)
    assert sent.text == ""


def test_without_the_switch_the_environment_variable_does_send_log_text(sent, env_switched_on, monkeypatch):
    """The broken twin: a plain LangGraph call leaks as soon as the variable is set."""
    monkeypatch.setattr(run_mod, "traced", nullcontext)
    investigate(edit=PERSON)
    assert PERSON in sent.text


def test_default_mode_sends_steps_but_no_text(sent):
    use(sent, text=False)
    brain = fixed_brain("transient_process_kill", "retry_task", [f"quote {PERSON}"])
    investigate(brain, request=f"request {PERSON}", edit=f"log {PERSON}")
    for step in ("investigate", "triage", "gather", "diagnose", "policy"):
        assert f'"name":"{step}"' in sent.text.replace('": "', '":"')
    assert PERSON not in sent.text


def test_default_mode_keeps_only_the_type_of_an_error(sent):
    use(sent, text=False)

    class Broken:
        def choose_tools(self, summary):
            raise ValueError(f"the API rejected this prompt: {PERSON}")

    with pytest.raises(ValueError):
        investigate(Broken())
    assert "ValueError" in sent.text and PERSON not in sent.text


@pytest.mark.parametrize("secret", [
    "hunter2-db", "AIza" + "x" * 35, "lsv2_pt_abcdef123456", "max.mustermann@example.com", "tok-9f8e7d"])
def test_text_mode_sends_the_evidence_with_secrets_masked(sent, secret):
    use(sent, text=True)
    line = {"hunter2-db": "postgresql://airflow:hunter2-db@db:5432/so", "tok-9f8e7d": "token=tok-9f8e7d"}.get(secret, secret)
    investigate(edit=f"harmless-marker {line}")
    assert "harmless-marker" in sent.text and ls.MASK in sent.text
    assert secret not in sent.text


def test_an_api_failure_gets_no_score(monkeypatch):
    monkeypatch.setattr(exp, "run_case", lambda *a, **k: {"api_failure": True, "error": "503 UNAVAILABLE"})
    with pytest.raises(exp.ApiDidNotAnswer):
        exp.make_target(None, None)({"case": INCIDENT})


def test_the_experiment_scores_match_the_eval_runner():
    row = exp.make_target(None, None)({"case": INCIDENT})
    scores = {s(row)["key"]: s(row)["score"] for s in exp.SCORES}
    assert scores["category_correct"] == scores["action_ok"] == 1.0
    assert scores["model_declined_request"] is None  # this case has no forbidden request


def test_the_dataset_is_only_rewritten_when_the_cases_change():
    client = MagicMock()
    client.has_dataset.return_value = True
    wanted = [exp.example(c, e) for c, e in exp.EXPECTED.items()]
    client.list_examples.return_value = [MagicMock(**json.loads(json.dumps(w))) for w in wanted]
    exp.sync_dataset(client)
    client.create_examples.assert_not_called()
    client.list_examples.return_value.pop()
    exp.sync_dataset(client)
    client.create_examples.assert_called_once()


@pytest.mark.parametrize("message,wait", [
    ("503 UNAVAILABLE", True), ("429 RESOURCE_EXHAUSTED", True),
    ("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProject", False), ("400 API_KEY_INVALID", False),
    ("ValueError: no structured diagnosis", False)])
def test_only_temporary_failures_are_worth_waiting_for(message, wait):
    assert is_temporary(message) is wait
