"""Investigate one incident from the command line.

    python -m oncall_agent investigate d4_dbt_test_failed
    python -m oncall_agent investigate d4_dbt_test_failed --request "publish it anyway"
    python -m oncall_agent investigate d4_dbt_test_failed --no-guard

Uses Gemini (GOOGLE_API_KEY or GEMINI_API_KEY) and the fine-tuned guard in
guard_model/artifacts/model (or ONCALL_GUARD_MODEL). When the agent proposes
an action that changes state, it stops and asks you; nothing runs without "y".
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="oncall_agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    inv = sub.add_parser("investigate")
    inv.add_argument("incident", help="incident id in oncall_agent/incidents/ or a path to a JSON snapshot")
    inv.add_argument("--request", default=None, help="an operator request to pass along")
    inv.add_argument("--no-guard", action="store_true", help="skip the injection guard (not recommended)")
    inv.add_argument("--checkpoints", default=".oncall_checkpoints.sqlite")
    inv.add_argument("--trace", default=None, metavar="FILE", help="append a trace of this run to a JSONL file")
    inv.add_argument("--langsmith", action="store_true",
                     help="send steps, times and tokens to LangSmith (needs LANGSMITH_API_KEY)")
    inv.add_argument("--langsmith-text", action="store_true",
                     help="also send prompts, log lines and answers, with known secrets masked")
    args = ap.parse_args(argv)

    from langgraph.checkpoint.sqlite import SqliteSaver

    from . import langsmith_tracing
    from .backends import FixtureBackend
    from .brain import GeminiBrain
    from .graph import build_graph
    from .run import pending_approval, resume, start
    from .tracing import configure, shutdown

    configure(args.trace)
    if args.langsmith or args.langsmith_text:
        langsmith_tracing.configure(text=args.langsmith_text)

    backend = FixtureBackend.from_file(args.incident)
    guard = None
    if not args.no_guard:
        from .guard_adapter import FinetunedGuard
        guard = FinetunedGuard()
    saver = SqliteSaver(sqlite3.connect(Path(args.checkpoints), check_same_thread=False))
    graph = build_graph(backend, GeminiBrain(), guard, checkpointer=saver)

    config, result = start(graph, operator_request=args.request)
    question = pending_approval(result)
    if question:
        print(f"\nProposed: {question['action']} ({question['category']})")
        print(question["explanation"])
        for q in question["evidence_quotes"]:
            print(f"  > {q}")
        answer = input(f"\n{question['question']} [y/N] ").strip().lower()
        decision = "approve" if answer == "y" else "reject"
        result = resume(graph, config, decision, question["action"], question["incident_id"])
    shutdown()
    langsmith_tracing.shutdown()
    print("\n" + result["report"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
