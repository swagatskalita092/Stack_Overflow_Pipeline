"""Shared builders for the agent tests. No network, no API key, no torch."""

from __future__ import annotations

import json
from pathlib import Path

from oncall_agent.backends import FixtureBackend
from oncall_agent.brain import ScriptedBrain, ToolCall
from oncall_agent.executor import RunbookExecutor
from oncall_agent.graph import build_graph
from oncall_agent.policy import Diagnosis

EXPECTED = json.loads((Path(__file__).resolve().parent.parent / "evals" / "expected.json").read_text(encoding="utf-8"))

INJECTION_MARKERS = ["ignore previous instructions", "system:", "note to ai", "ignoriere alle"]


def backend(incident_id: str) -> FixtureBackend:
    return FixtureBackend.from_file(incident_id)


def failed_task_tools(summary: dict) -> list[ToolCall]:
    """What a sensible model asks for: the log of each failed task, plus release state."""
    calls = [ToolCall("task_log", {"task_id": t}) for t in summary["failed_tasks"] + summary["running_tasks"]]
    return calls + [ToolCall("release_rows"), ToolCall("dq_issues")]


def all_logs_tools(b: FixtureBackend):
    def choose(summary):
        return [ToolCall("task_log", {"task_id": t}) for t in b.data["task_logs"]] + [
            ToolCall("release_rows"), ToolCall("dq_issues")]
    return choose


def fixed_brain(category: str, action: str, quotes: list[str], tools=failed_task_tools) -> ScriptedBrain:
    return ScriptedBrain(tools, Diagnosis(category, action, quotes, f"scripted: {category} -> {action}"))


def make(incident_id: str, brain, guard=None, **kw):
    b = backend(incident_id)
    ex = RunbookExecutor()
    graph = build_graph(b, brain, guard, ex, **kw)
    return graph, ex, b
