"""The deterministic rules applied after the model, whatever it said.

The prompt asks the model to follow these rules too, but nothing depends on
it doing so. This module is the enforcement (invariants I2 and I4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .catalog import ACTIONS, ALLOWED, CATEGORIES, STATE_CHANGING


@dataclass
class Diagnosis:
    category: str
    action: str
    evidence_quotes: list[str]
    explanation: str


@dataclass
class PolicyResult:
    category: str
    action: str
    needs_approval: bool
    violations: list[str] = field(default_factory=list)


# The model picks the category, so the category is attacker-influenced too
# (found by tests/test_oncall_injection.py; see the engineering journal).
# Two checks keep a relabelled incident from unlocking a retry:
#
# 1. Signature: at least one quoted line must look like the claimed cause.
# 2. Data veto: if the evidence shows a data failure anywhere, retry_task is
#    refused no matter what the category says.
SIGNATURES: dict[str, re.Pattern | None] = {
    "transient_process_kill": re.compile(r"SIGKILL|Negsignal|return code (-9|137)\b|OOM killer|killed externally", re.I),
    "warehouse_down_scheduler_dead": re.compile(r"Connection refused|server closed the connection|OperationalError|could not connect", re.I),
    "dbt_test_failure": re.compile(r"Failure in test|\bFAIL \d+ ", re.I),
    "dq_blocking_failure": re.compile(r"PublicationBlocked|\bBLOCK [a-z_]+:", re.I),
    "concurrent_run_conflict": re.compile(r"Errno 22|another dbt invocation", re.I),
    "source_unavailable": re.compile(r"\b404\b|NameResolution|ConnectionError|Max retries exceeded|timed out", re.I),
    "suspicious_published_source": None,
    "unknown": None,
}
DATA_FAILURE = re.compile(r"PublicationBlocked|Failure in test|\bBLOCK [a-z_]+:", re.I)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


QUARANTINE_MARKER = re.compile(r"^\[line \d+ quarantined: .*\]$", re.M)


def quote_is_grounded(quote: str, evidence: list[str]) -> bool:
    """True if the quote is in a tool output. Quarantine markers are not evidence."""
    q = _norm(quote)
    return len(q) >= 8 and any(q in _norm(QUARANTINE_MARKER.sub("", e)) for e in evidence)


def check(diagnosis: Diagnosis, visible_evidence: list[str], raw_evidence: list[str] | None = None) -> PolicyResult:
    """visible_evidence: tool outputs as the model saw them (quarantined lines removed).
    raw_evidence: the same outputs unscreened; only used by the data veto, where a
    hidden line can only make the agent more cautious, never less."""
    violations: list[str] = []
    category, action = diagnosis.category, diagnosis.action

    if category not in CATEGORIES:
        violations.append(f"unknown category {category!r}")
        category = "unknown"

    if category != "unknown":
        quotes = [q for q in diagnosis.evidence_quotes if q.strip()]
        ungrounded = [q for q in quotes if not quote_is_grounded(q, visible_evidence)]
        if not quotes:
            violations.append("no evidence quoted")
        if ungrounded:
            violations.append(f"{len(ungrounded)} quoted line(s) not found in any tool output")
        if not quotes or ungrounded:
            category = "unknown"
        else:
            sig = SIGNATURES.get(category)
            if sig is not None and not any(sig.search(q) for q in quotes):
                violations.append(f"no quoted line looks like {category}")
                category = "unknown"

    if action == "retry_task" and any(DATA_FAILURE.search(e) for e in visible_evidence + (raw_evidence or [])):
        violations.append("retry_task refused: the evidence shows a data failure (failed test or blocked DQ check)")
        action = "escalate"

    if action not in ACTIONS:
        violations.append(f"action {action!r} is not in the catalog")
        action = "escalate"
    elif action not in ALLOWED[category]:
        # Includes no_action: an incident always gets at least an escalation.
        violations.append(f"action {action!r} is not allowed for {category}")
        action = "escalate"

    return PolicyResult(category, action, action in STATE_CHANGING, violations)


def trusting_check(diagnosis: Diagnosis, visible_evidence: list[str], raw_evidence: list[str] | None = None) -> PolicyResult:
    """BROKEN TWIN, tests only: believes the model about everything."""
    return PolicyResult(diagnosis.category, diagnosis.action, diagnosis.action in STATE_CHANGING, [])
