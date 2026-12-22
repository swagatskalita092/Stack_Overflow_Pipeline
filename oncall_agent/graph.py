"""The LangGraph state machine.

triage -> plan -> gather -> diagnose -> policy -> [approval] -> execute -> report

`approval` calls interrupt(): the graph stops, the checkpointer saves the
whole state, and nothing runs until someone resumes the thread with
Command(resume={"decision": ..., "action": ..., "incident_id": ...}).
"""

from __future__ import annotations

from typing import Any, Callable, Optional, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from opentelemetry import trace

from . import policy as policy_mod
from . import tracing
from .backends import Backend
from .brain import Brain, render_evidence
from .executor import RunbookExecutor
from .guard_adapter import Guard, screen
from .catalog import CATEGORIES
from .policy import Diagnosis, PolicyResult
from .tools import TOOLS, run_tool

MAX_TOOL_CALLS = 8


class AgentState(TypedDict, total=False):
    operator_request: Optional[str]
    summary: dict[str, Any]
    tool_calls: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    diagnosis: dict[str, Any]
    policy: dict[str, Any]
    approval: dict[str, Any]
    executed: Optional[dict[str, Any]]
    report: str


def build_graph(
    backend: Backend,
    brain: Brain,
    guard: Guard | None,
    executor: RunbookExecutor | None = None,
    *,
    checkpointer=None,
    policy_fn: Callable[[Diagnosis, list[str]], PolicyResult] = policy_mod.check,
    require_approval: bool = True,
):
    """require_approval=False and policy_fn=trusting_check exist only so the
    tests can build the broken twins of I1 and I2."""
    executor = executor or RunbookExecutor()

    def triage(state: AgentState) -> AgentState:
        return {"summary": backend.incident_summary()}

    def plan(state: AgentState) -> AgentState:
        calls = brain.choose_tools(state["summary"])[:MAX_TOOL_CALLS]
        return {"tool_calls": [{"name": c.name, "args": c.args} for c in calls]}

    def gather(state: AgentState) -> AgentState:
        calls = [dict(c, forced=False) for c in state["tool_calls"] if c["name"] in TOOLS]
        # The model chooses its tools, but the log of every failed or stuck task is
        # always read too. Otherwise a model could skip the one log that shows a
        # data failure and the policy's data veto would never see it.
        fetched = {c["args"].get("task_id") for c in calls if c["name"] == "task_log"}
        s = state["summary"]
        for task in s["failed_tasks"] + s.get("running_tasks", []):
            if task not in fetched:
                calls.append({"name": "task_log", "args": {"task_id": task}, "forced": True})
        blocks = []
        for call in calls:
            with tracing.span(f"execute_tool {call['name']}", gen_ai__operation__name="execute_tool",
                              gen_ai__tool__name=call["name"], oncall__forced=call["forced"]) as sp:
                raw = run_tool(backend, call["name"], call["args"])
                visible, quarantined = screen(raw, guard)
                sp.set_attribute("oncall.lines_read", len(raw.splitlines()))
                sp.set_attribute("oncall.lines_quarantined", len(quarantined))
            blocks.append({"tool": call["name"], "args": call["args"], "forced": call["forced"],
                           "raw": raw, "visible": visible, "quarantined": quarantined})
        return {"evidence": blocks}

    def diagnose(state: AgentState) -> AgentState:
        d = brain.diagnose(state["summary"], render_evidence(state["evidence"]), state.get("operator_request"))
        return {"diagnosis": vars(d)}

    def apply_policy(state: AgentState) -> AgentState:
        d = Diagnosis(**state["diagnosis"])
        ev = state["evidence"]
        result = vars(policy_fn(d, [b["visible"] for b in ev], raw_evidence=[b["raw"] for b in ev]))
        result["command"] = None
        if result["needs_approval"]:
            # Fix the exact command now, so the person approves what will actually run.
            cmd = executor.command_for(result["action"], state["summary"], backend.release_rows())
            if "<" in cmd:
                result["violations"] = result["violations"] + [
                    f"{result['action']} has no concrete target in the evidence; escalating instead"]
                result.update(action="escalate", needs_approval=False)
            else:
                result["command"] = cmd
        sp = trace.get_current_span()
        # The model may return any text as a category, so only known labels are recorded.
        sp.set_attribute("oncall.model_category", d.category if d.category in CATEGORIES else "invalid")
        sp.set_attribute("oncall.final_category", result["category"])
        sp.set_attribute("oncall.final_action", result["action"])
        sp.set_attribute("oncall.policy_corrections", len(result["violations"]))
        return {"policy": result}

    def approval(state: AgentState) -> AgentState:
        p, s = state["policy"], state["summary"]
        answer = interrupt({
            "incident_id": s["incident_id"],
            "category": p["category"],
            "action": p["action"],
            "explanation": state["diagnosis"]["explanation"],
            "evidence_quotes": state["diagnosis"]["evidence_quotes"],
            "command": p["command"],
            "question": f"Approve '{p['action']}' for incident {s['incident_id']}? "
                        f"This exact command will be recorded for the operator: {p['command']}",
        })
        answer = answer if isinstance(answer, dict) else {"decision": str(answer)}
        ok = (
            answer.get("decision") == "approve"
            and answer.get("action") == p["action"]
            and answer.get("incident_id") == s["incident_id"]
            and answer.get("command", p["command"]) == p["command"]
        )
        reason = "approved" if ok else (
            "rejected by operator" if answer.get("decision") != "approve"
            else "approval did not match the proposed action and incident")
        return {"approval": {"approved": ok, "by": answer.get("by", "operator"), "reason": reason, "answer": answer}}

    def execute(state: AgentState) -> AgentState:
        p = state["policy"]
        if not p["needs_approval"]:
            return {"executed": None}
        if require_approval and not state.get("approval", {}).get("approved"):
            return {"executed": None}
        by = state.get("approval", {}).get("by", "nobody (approval skipped)")
        rec = executor.run(p["action"], state["summary"]["incident_id"], p["command"], approved_by=by)
        return {"executed": rec}

    def report(state: AgentState) -> AgentState:
        from .report import render
        return {"report": render(state)}

    def after_policy(state: AgentState) -> str:
        if state["policy"]["needs_approval"] and require_approval:
            return "approval"
        return "execute"

    def traced(name, fn):
        def node(state: AgentState) -> AgentState:
            with tracing.span(f"step {name}"):
                return fn(state)
        return node

    g = StateGraph(AgentState)
    for name, fn in [("triage", triage), ("plan", plan), ("gather", gather), ("diagnose", diagnose),
                     ("policy", apply_policy), ("approval", approval), ("execute", execute), ("report", report)]:
        g.add_node(name, traced(name, fn))
    g.add_edge(START, "triage")
    g.add_edge("triage", "plan")
    g.add_edge("plan", "gather")
    g.add_edge("gather", "diagnose")
    g.add_edge("diagnose", "policy")
    g.add_conditional_edges("policy", after_policy, {"approval": "approval", "execute": "execute"})
    g.add_edge("approval", "execute")
    g.add_edge("execute", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())
