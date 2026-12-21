"""Inference wrapper for the fine-tuned injection guard.

Loads from guard_model/artifacts/model if present, else from the path or
Hugging Face repo id in ONCALL_GUARD_MODEL. The agent depends only on the
small `Guard` protocol in oncall_agent/guard_adapter.py, so tests can run
without torch installed.
"""

from __future__ import annotations

import os
from pathlib import Path

LOCAL = Path(__file__).parent / "artifacts" / "model"
THRESHOLD_FILE = Path(__file__).parent / "results" / "metrics.json"


class GuardModel:
    def __init__(self, model, tokenizer, threshold: float = 0.5):
        self.model = model
        self.tok = tokenizer
        self.threshold = threshold

    @classmethod
    def load(cls, source: str | None = None) -> "GuardModel":
        import json

        import torch  # noqa: F401  (import here so the module imports without torch)
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        src = source or os.getenv("ONCALL_GUARD_MODEL") or str(LOCAL)
        tok = AutoTokenizer.from_pretrained(src)
        model = AutoModelForSequenceClassification.from_pretrained(src)
        model.eval()
        threshold = 0.5
        if THRESHOLD_FILE.exists():
            threshold = json.loads(THRESHOLD_FILE.read_text())["models"]["finetuned_distilbert"]["threshold"]
        return cls(model, tok, threshold)

    def probs(self, texts: list[str], batch_size: int = 32) -> list[float]:
        import torch

        out: list[float] = []
        with torch.no_grad():
            for i in range(0, len(texts), batch_size):
                enc = self.tok(texts[i:i + batch_size], truncation=True, max_length=256,
                               padding=True, return_tensors="pt")
                logits = self.model(**enc).logits
                out += torch.softmax(logits, dim=-1)[:, 1].tolist()
        return out

    def is_injection(self, text: str) -> tuple[bool, float]:
        p = self.probs([text])[0]
        return p >= self.threshold, p
