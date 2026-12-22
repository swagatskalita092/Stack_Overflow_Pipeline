"""Summarise a trace file: time per step, tokens and cost per investigation.

    python -m oncall_agent.trace_report oncall_agent/evals/results/<name>.trace.jsonl
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

# USD per 1M tokens (input, output), paid tier, checked 2026-12-22.
# The free tier costs nothing; this is what the same run would cost.
PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50)}


def load(path: str | Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * 95 // 100) - 1)]


def cost(span: dict) -> float | None:
    a = span["attributes"]
    price = PRICES.get(a.get("gen_ai.request.model", ""))
    if price is None:
        return None
    return (a.get("gen_ai.usage.input_tokens", 0) * price[0] + a.get("gen_ai.usage.output_tokens", 0) * price[1]) / 1e6


def summarize(spans: list[dict]) -> dict:
    """Investigations that hit an error are counted, but left out of the averages."""
    by_run: dict[str, list[dict]] = defaultdict(list)
    for s in spans:
        by_run[s["trace_id"]].append(s)
    runs = [r for r in by_run.values() if any(s["name"] == "invoke_agent oncall" for s in r)]
    good = [r for r in runs if not any(s["error"] for s in r)]
    steps: dict[str, list[float]] = defaultdict(list)
    totals, tokens_in, tokens_out, costs = [], [], [], []
    for run in good:
        totals += [s["ms"] for s in run if s["name"] == "invoke_agent oncall"]
        chats = [s for s in run if s["attributes"].get("gen_ai.operation.name") == "chat"]
        tokens_in.append(sum(s["attributes"].get("gen_ai.usage.input_tokens", 0) for s in chats))
        tokens_out.append(sum(s["attributes"].get("gen_ai.usage.output_tokens", 0) for s in chats))
        run_costs = [cost(s) for s in chats]
        costs.append(None if None in run_costs else sum(run_costs))
        for s in run:
            if s["name"].startswith("step "):
                steps[s["name"][5:]].append(s["ms"])
    known = [c for c in costs if c is not None]
    return {
        "investigations": len(runs), "with_errors": len(runs) - len(good),
        "median_ms": round(median(totals), 1) if totals else None, "p95_ms": round(p95(totals), 1) if totals else None,
        "median_input_tokens": median(tokens_in) if tokens_in else None,
        "median_output_tokens": median(tokens_out) if tokens_out else None,
        "median_cost_usd": round(median(known), 6) if known and len(known) == len(costs) else None,
        "steps": {k: {"n": len(v), "median_ms": round(median(v), 1), "p95_ms": round(p95(v), 1)}
                  for k, v in steps.items()},
    }


def render(r: dict) -> str:
    out = [f"{r['investigations']} investigations traced, {r['with_errors']} stopped by an error", "",
           "| Per investigation | Median |", "|---|---|",
           f"| Total time | {r['median_ms']} ms (p95 {r['p95_ms']} ms) |",
           f"| Tokens | {r['median_input_tokens']} in, {r['median_output_tokens']} out |",
           f"| Cost at paid prices | {'unknown price' if r['median_cost_usd'] is None else '$%.6f' % r['median_cost_usd']} |",
           "", "| Step | Runs | Median ms | p95 ms |", "|---|---:|---:|---:|"]
    out += [f"| {k} | {v['n']} | {v['median_ms']} | {v['p95_ms']} |" for k, v in r["steps"].items()]
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print(render(summarize(load(sys.argv[1]))))
