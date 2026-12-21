"""Helpers to start, inspect and resume one investigation (one LangGraph thread)."""

from __future__ import annotations

import uuid
from typing import Any

from langgraph.types import Command


def start(graph, operator_request: str | None = None, thread_id: str | None = None) -> tuple[dict, dict[str, Any]]:
    """Run until the graph finishes or stops for approval. Returns (config, result)."""
    config = {"configurable": {"thread_id": thread_id or str(uuid.uuid4())}}
    result = graph.invoke({"operator_request": operator_request}, config)
    return config, result


def pending_approval(result: dict[str, Any]) -> dict[str, Any] | None:
    """The approval question if the graph is waiting, else None."""
    interrupts = result.get("__interrupt__") or []
    return interrupts[0].value if interrupts else None


def resume(graph, config: dict, decision: str, action: str, incident_id: str, by: str = "operator") -> dict[str, Any]:
    return graph.invoke(
        Command(resume={"decision": decision, "action": action, "incident_id": incident_id, "by": by}),
        config,
    )
