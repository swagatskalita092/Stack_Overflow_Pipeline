"""Optional LangSmith tracing. Off unless `configure()` is called.

LangGraph sends every state, prompt and answer to LangSmith as soon as
LANGSMITH_TRACING=true is set in the environment. That would quietly break the
rule that a trace holds no log text (RISKS.md I7), so the agent ignores that
variable: every graph call runs inside `traced()`, which switches LangSmith off
unless this module was configured.

Two modes:
- default: names, times, tokens and errors by type. No inputs or outputs.
- text=True: prompts, evidence and answers too, with known secrets masked.
  Masking finds passwords and keys, not every kind of personal data, so this
  mode is for the test incidents or logs you are allowed to share.

Needs LANGSMITH_API_KEY. Accounts outside the default US region also need the
API address of their region, e.g. LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from typing import Any, Iterator

PROJECT = "oncall-agent"
MASK = "[masked]"

_client = None

_SECRETS = [
    {"pattern": re.compile(r"(?<=://)[^\s/@:]+:[^\s/@]+(?=@)"), "replace": MASK},  # user:password in a database URL
    {"pattern": re.compile(r"(?i)\b(?:password|passwd|secret|token|api[_-]?key)\b[\"']?\s*[=:]\s*[\"']?[^\s\"',;]+"),
     "replace": MASK},
    {"pattern": re.compile(r"\b(?:AIza[\w-]{20,}|AKIA[A-Z0-9]{12,}|lsv2_\w+|gh[pousr]_\w{20,}|sk-[\w-]{20,})"),
     "replace": MASK},
    {"pattern": re.compile(r"(?i)\bbearer\s+[\w.~+/=-]{8,}"), "replace": MASK},
    {"pattern": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "replace": MASK},  # email addresses
]


def make_client(text: bool = False, **kwargs: Any):
    from langsmith import Client
    from langsmith.anonymizer import create_anonymizer

    if not (os.getenv("LANGSMITH_API_KEY") or kwargs.get("api_key")):
        raise SystemExit("Set LANGSMITH_API_KEY to use LangSmith (smith.langchain.com, Settings, API Keys).")
    mask = create_anonymizer(_SECRETS, max_depth=20)

    def clean(data: Any) -> Any:
        # The client passes error messages through here as {"error": text}. API
        # errors can quote the prompt, so without text only the type is kept.
        if not text and isinstance(data, dict) and set(data) == {"error"}:
            return {"error": re.match(r"\w*", str(data["error"])).group() or "Error"}
        return mask(data)

    return Client(anonymizer=clean, hide_inputs=not text, hide_outputs=not text, **kwargs)


def configure(text: bool = False, client=None) -> None:
    global _client
    _client = client or make_client(text)


def shutdown() -> None:
    """Send what is still waiting, then switch tracing off."""
    global _client
    if _client:
        _client.flush()
    _client = None


@contextmanager
def traced(project: str | None = None) -> Iterator[None]:
    """LangSmith on if configured, and always off otherwise, whatever the environment says."""
    from langsmith import get_tracing_context, tracing_context

    if _client is None:
        with tracing_context(enabled=False):
            yield
        return
    current = get_tracing_context()
    if current.get("parent"):  # inside an experiment: keep its project and parent run
        yield
        return
    with tracing_context(enabled=True, client=_client, project_name=project or os.getenv("LANGSMITH_PROJECT", PROJECT)):
        yield
