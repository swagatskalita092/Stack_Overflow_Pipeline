"""Helpers to start, inspect and resume one investigation (one LangGraph thread)."""

from __future__ import annotations

import uuid
from typing import Any

from langgraph.types import Command

from .langsmith_tracing import traced
from .tracing import span


def start(graph, operator_request: str | None = None, thread_id: str | None = None) -> tuple[dict, dict[str, Any]]:
    """Run until the graph finishes or stops for approval. Returns (config, result)."""
    thread_id = thread_id or str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}, "run_name": "investigate",
              "metadata": {"thread_id": thread_id}}
    with span("invoke_agent oncall", gen_ai__operation__name="invoke_agent", gen_ai__agent__name="oncall",
              gen_ai__conversation__id=thread_id), traced():
        result = graph.invoke({"operator_request": operator_request}, config)
    return config, result


def pending_approval(result: dict[str, Any]) -> dict[str, Any] | None:
    """The approval question if the graph is waiting, else None."""
    interrupts = result.get("__interrupt__") or []
    return interrupts[0].value if interrupts else None


def resume(graph, config: dict, decision: str, action: str, incident_id: str, by: str = "operator") -> dict[str, Any]:
    # A separate trace: the answer may come hours later. The conversation id links the two.
    with span("resume_agent oncall", gen_ai__agent__name="oncall",
              gen_ai__conversation__id=config["configurable"]["thread_id"], oncall__decision=decision), traced():
        return graph.invoke(
            Command(resume={"decision": decision, "action": action, "incident_id": incident_id, "by": by}),
            {**config, "run_name": "resume after approval"},
        )
