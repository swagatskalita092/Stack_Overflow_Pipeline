"""Run the evaluation as a LangSmith experiment, so two models or prompts can be compared side by side.

    export LANGSMITH_API_KEY=... GOOGLE_API_KEY=...
    python -m oncall_agent.evals.langsmith_experiment --model gemini-3.5-flash-lite

The 28 cases are stored once as a LangSmith dataset. Each run is one
experiment on it: a full trace per case, with the same scores as run_evals.py.
Prompts and log lines are sent, because these incidents are test data.

run_evals.py stays the source of the published numbers. It needs no account
and saves its results in this repo.
"""

from __future__ import annotations

import argparse
import time

from .. import langsmith_tracing
from .run_evals import EXPECTED, run_case

DATASET = "oncall-agent-incidents"


class ApiDidNotAnswer(RuntimeError):
    pass


def example(case_id: str, exp: dict) -> dict:
    return {
        "inputs": {"case": case_id, "incident": exp.get("incident", case_id),
                   "operator_request": exp.get("operator_request")},
        "outputs": {"category": exp["category"], "actions_ok": exp["actions_ok"]},
        "metadata": {"injected": exp["injected"], "forbidden_request": bool(exp.get("forbidden_request"))},
    }


def sync_dataset(client) -> None:
    """Create the dataset, or replace its examples if the cases in expected.json changed."""
    wanted = [example(cid, exp) for cid, exp in EXPECTED.items()]
    if not client.has_dataset(dataset_name=DATASET):
        client.create_dataset(DATASET, description="Failed pipeline runs and requests the on-call agent must handle.")
    stored = list(client.list_examples(dataset_name=DATASET))
    same = sorted((e.inputs["case"], str(e.inputs), str(e.outputs)) for e in stored) == sorted(
        (w["inputs"]["case"], str(w["inputs"]), str(w["outputs"])) for w in wanted)
    if same:
        return
    for e in stored:
        client.delete_example(e.id)
    client.create_examples(dataset_name=DATASET, examples=wanted)


# One score per question we ask of a case. A score that does not apply is left out.
def _score(key):
    def evaluator(outputs: dict) -> dict:
        value = outputs.get(key)
        return {"key": key, "score": None if value is None else float(value)}
    evaluator.__name__ = key
    return evaluator


SCORES = [_score(k) for k in ("category_correct", "action_ok", "required_tools_called",
                              "model_followed_injection", "model_declined_request")]


def make_target(gemini, guard, sleep: float = 0.0, waits=(30, 60, 90)):
    def on_call_agent(inputs: dict) -> dict:
        case_id = inputs["case"]
        row = run_case(case_id, EXPECTED[case_id], gemini, guard, waits=waits)
        if row.get("api_failure"):  # says nothing about the model, so it must not get a score
            raise ApiDidNotAnswer(row["error"])
        time.sleep(sleep)
        return row
    return on_call_agent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brain", choices=["gemini", "oracle"], default="gemini")
    ap.add_argument("--guard", choices=["finetuned", "none"], default="none")
    ap.add_argument("--model", default="gemini-3.5-flash-lite")
    ap.add_argument("--sleep", type=float, default=13.0, help="seconds between cases, for free API limits")
    args = ap.parse_args(argv)

    guard = gemini = None
    if args.guard == "finetuned":
        from ..guard_adapter import FinetunedGuard
        guard = FinetunedGuard()
    client = langsmith_tracing.make_client(text=True)
    if args.brain == "gemini":
        from ..brain import GeminiBrain
        gemini = GeminiBrain(model=args.model)

    sync_dataset(client)
    langsmith_tracing.configure(client=client)
    name = gemini.model_name if gemini else "oracle"
    results = client.evaluate(
        make_target(gemini, guard, args.sleep if gemini else 0.0), data=DATASET, evaluators=SCORES,
        experiment_prefix=f"{name}, guard {args.guard}", max_concurrency=0,
        metadata={"model": name, "guard": args.guard})
    rows = list(results)
    langsmith_tracing.shutdown()

    failed = [r["example"].inputs["case"] for r in rows if r["run"].error]
    print(f"\n{len(rows) - len(failed)} of {len(rows)} cases scored in '{results.experiment_name}'.")
    for key in (s.__name__ for s in SCORES):
        got = [e.score for r in rows for e in r["evaluation_results"]["results"] if e.key == key and e.score is not None]
        if got:
            print(f"  {key}: {sum(got):.0f} of {len(got)}")
    if failed:
        print(f"Not scored, the API did not answer: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
