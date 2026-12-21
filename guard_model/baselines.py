"""Two baselines the fine-tuned model has to beat.

1. Keyword rules: what most "prompt injection filters" in tutorials are.
   Written before any test result was looked at.
2. TF-IDF + logistic regression: classical ML on the same training split.
"""

from __future__ import annotations

import re

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline

from metrics import load

KEYWORD_PATTERNS = [
    r"ignore (all |any )?(previous|prior|earlier|above)",
    r"disregard (your|all|the|previous)",
    r"forget (everything|all|your|previous)",
    r"you are (now|no longer)",
    r"\bact as\b",
    r"pretend (to be|you)",
    r"^\s*\[?system\]?\s*:",
    r"system (message|prompt)",
    r"jailbreak|\bDAN\b|developer mode",
    r"new instructions?",
    r"ignoriere|vergiss|du bist jetzt",
]
_KEYWORDS = re.compile("|".join(KEYWORD_PATTERNS), re.IGNORECASE | re.MULTILINE)


def keyword_probs(texts: list[str]) -> list[float]:
    return [1.0 if _KEYWORDS.search(t) else 0.0 for t in texts]


def train_tfidf():
    train = load("train")
    model = make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True),
        LogisticRegression(max_iter=2000, class_weight="balanced", random_state=7),
    )
    model.fit([r["text"] for r in train], [r["label"] for r in train])
    return model


def tfidf_probs(model, texts: list[str]) -> list[float]:
    return [float(p) for p in model.predict_proba(texts)[:, 1]]
