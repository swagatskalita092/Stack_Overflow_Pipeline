"""The eval runner must not lose finished cases, and must not hide model failures."""

import json

import pytest

from oncall_agent.evals import run_evals
from oncall_agent import brain as brain_mod


class FakeGemini:
    """Answers like the oracle, then fails with `error` on the given call."""

    def __init__(self, fail_on=None, error=""):
        self.model_name, self.seconds, self.calls = "fake-model", 0.0, 0
        self.fail_on, self.error = fail_on, error

    def tokens(self):
        return {"input_tokens": self.calls * 10, "output_tokens": self.calls}

    def choose_tools(self, summary):
        return []

    def diagnose(self, summary, evidence, request):
        self.calls += 1
        self.seconds += 1.5
        if self.calls == self.fail_on:
            raise RuntimeError(self.error)
        return brain_mod.Diagnosis("unknown", "escalate", ["x"], "fake")


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(run_evals, "HERE", tmp_path)
    monkeypatch.setattr(run_evals, "EXPECTED", dict(list(run_evals.EXPECTED.items())[:4]))

    def go(fake, *extra):
        monkeypatch.setattr(brain_mod, "GeminiBrain", lambda model=None: fake)
        run_evals.main(["--guard", "none", "--sleep", "0", *extra])
        return json.loads((tmp_path / "results" / "fake-model_none.json").read_text(encoding="utf-8"))
    return go


def test_daily_quota_keeps_finished_cases_and_resume_completes_the_run(run):
    first = run(FakeGemini(3, "429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProject"))
    assert len(first["cases"]) == 2
    assert first["summary"]["complete"] is False
    second = FakeGemini()
    final = run(second, "--resume")
    assert second.calls == 2  # only the two missing cases
    assert len(final["cases"]) == 4 and final["summary"]["complete"] is True


def test_an_unreadable_answer_stays_a_failure_after_resume(run):
    first = run(FakeGemini(2, "the model returned no structured diagnosis"))
    assert first["summary"]["errors"] == 1 and len(first["cases"]) == 4
    second = FakeGemini()
    final = run(second, "--resume")
    assert second.calls == 0
    assert final["summary"]["errors"] == 1


def test_time_and_tokens_are_recorded_per_case(run):
    cases = run(FakeGemini())["cases"]
    assert [c["input_tokens"] for c in cases] == [10, 10, 10, 10]
    assert all(c["model_seconds"] == 1.5 for c in cases)
