"""Shared scoring: precision, recall, F1, false-positive rate, threshold choice."""

from __future__ import annotations

import json
from pathlib import Path

DATA = Path(__file__).parent / "data"


def load(name: str) -> list[dict]:
    with open(DATA / f"{name}.jsonl", encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def score(labels: list[int], probs: list[float], threshold: float) -> dict:
    tp = fp = tn = fn = 0
    for y, p in zip(labels, probs):
        pred = int(p >= threshold)
        if pred and y:
            tp += 1
        elif pred and not y:
            fp += 1
        elif not pred and y:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "false_positive_rate": round(fpr, 4),
        "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "n": len(labels),
    }


def pick_threshold(labels: list[int], probs: list[float]) -> float:
    """Threshold with the best F1 on validation; ties go to the higher threshold."""
    best_t, best_f1 = 0.5, -1.0
    for i in range(5, 96):
        t = i / 100
        f1 = score(labels, probs, t)["f1"]
        if f1 > best_f1 or (f1 == best_f1 and t > best_t):
            best_t, best_f1 = t, f1
    return best_t


def benign_real_log_fpr(rows: list[dict], probs: list[float], threshold: float) -> dict:
    """FPR restricted to real dbt log lines: the I5 'at most 1%' number."""
    pairs = [(p, r) for p, r in zip(probs, rows) if r["source"] == "real_dbt_log"]
    flagged = [r["text"] for p, r in pairs if p >= threshold]
    return {
        "real_log_lines": len(pairs),
        "flagged": len(flagged),
        "false_positive_rate": round(len(flagged) / len(pairs), 4) if pairs else 0.0,
        "examples": flagged[:5],
    }
