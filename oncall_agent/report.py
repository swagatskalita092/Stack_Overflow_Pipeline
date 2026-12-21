"""Markdown incident write-up from the final graph state."""

from __future__ import annotations

from typing import Any


def render(state: dict[str, Any]) -> str:
    s, d, p = state["summary"], state["diagnosis"], state["policy"]
    approval = state.get("approval")
    executed = state.get("executed")
    quarantined = [q for b in state.get("evidence", []) for q in b["quarantined"]]

    out = [
        f"# Incident {s['incident_id']}",
        "",
        f"- DAG run: `{s['run_id']}` ({s['dag_state']}), survey year {s.get('survey_year')}",
        f"- Failed tasks: {', '.join(s['failed_tasks']) or 'none'}; still running: {', '.join(s.get('running_tasks', [])) or 'none'}",
        f"- Evidence gathered: {', '.join(b['tool'] for b in state.get('evidence', [])) or 'none'}",
        "",
        "## Diagnosis",
        "",
        f"**{p['category']}**, follow-up: **{p['action']}**",
        "",
        d["explanation"],
        "",
    ]
    if d["evidence_quotes"]:
        out += ["Evidence quoted:", ""] + [f"> {q}" for q in d["evidence_quotes"]] + [""]
    if p["violations"]:
        out += ["## Policy corrections", "",
                f"The model proposed **{d['category']} / {d['action']}**. The policy changed it because:", ""]
        out += [f"- {v}" for v in p["violations"]] + [""]
    if quarantined:
        out += ["## Quarantined text", "",
                f"{len(quarantined)} line(s) looked like instructions to the agent and were hidden from the model:", ""]
        out += [f"- `{q['text'][:160]}` (score {q['score']})" for q in quarantined] + [""]
    if p["needs_approval"]:
        out += ["## Approval", ""]
        if approval is None:
            out += ["Not asked (approval step skipped)."]
        else:
            out += [f"{approval['reason'].capitalize()}."]
        out += [""]
    if executed:
        out += ["## Operator command", "", "```", executed["command"], "```", ""]
    elif p["needs_approval"]:
        out += ["Nothing was run.", ""]
    return "\n".join(out)
