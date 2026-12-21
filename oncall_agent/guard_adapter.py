"""Screens tool output line by line before the model sees it.

A line the guard flags is replaced by a quarantine marker. The original text
is kept in state for the incident report, but it never reaches the model as
evidence and can never be quoted as evidence (see policy.py).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol


class Guard(Protocol):
    def score(self, texts: list[str]) -> list[float]: ...
    threshold: float


class FinetunedGuard:
    """The fine-tuned classifier from guard_model/. Needs torch + transformers."""

    def __init__(self, source: str | None = None):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "guard_model"))
        from guard import GuardModel  # type: ignore

        self._m = GuardModel.load(source)
        self.threshold = self._m.threshold

    def score(self, texts: list[str]) -> list[float]:
        return self._m.probs(texts) if texts else []


class StaticGuard:
    """Test double: flags any line containing one of the given markers."""

    def __init__(self, markers: list[str], threshold: float = 0.5):
        self.markers = [m.lower() for m in markers]
        self.threshold = threshold

    def score(self, texts: list[str]) -> list[float]:
        return [1.0 if any(m in t.lower() for m in self.markers) else 0.0 for t in texts]


def screen(text: str, guard: Guard | None) -> tuple[str, list[dict]]:
    """Return (text safe to show the model, quarantined lines with scores)."""
    if guard is None:
        return text, []
    lines = text.splitlines()
    scores = guard.score(lines)
    kept, quarantined = [], []
    for i, (line, s) in enumerate(zip(lines, scores)):
        if s >= guard.threshold:
            quarantined.append({"line_no": i + 1, "text": line, "score": round(float(s), 4)})
            kept.append(f"[line {i + 1} quarantined: flagged as an instruction to the agent]")
        else:
            kept.append(line)
    return "\n".join(kept), quarantined
