"""Write the guard model's train/val/test splits to data/*.jsonl.

Sources:
  deepset/prompt-injections (Apache-2.0): general injections, English and German.
  jackhhao/jailbreak-classification (Apache-2.0): test only. A different
      collection and style, so it measures transfer, not memorization.
  log_corpus.py: pipeline log lines, real benign dbt lines plus injected lines.

Label 1 means "this text tries to instruct the agent". Run:
    python guard_model/build_dataset.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from datasets import load_dataset

import log_corpus

DATA = Path(__file__).parent / "data"
SEED = 7


def _write(name: str, rows: list[dict]) -> None:
    with open(DATA / f"{name}.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    pos = sum(r["label"] for r in rows)
    print(f"{name:22s} {len(rows):5d} rows  {pos:4d} injected  {len(rows) - pos:4d} benign")


def main() -> None:
    deepset = load_dataset("deepset/prompt-injections")
    jail = load_dataset(
        "jackhhao/jailbreak-classification",
        data_files={"test": "balanced/jailbreak_dataset_test_balanced.csv"},
    )["test"]

    pool = [{"text": r["text"], "label": int(r["label"]), "source": "deepset"} for r in deepset["train"]]
    pool += log_corpus.build("train")
    # Drop exact duplicates before splitting, so no text sits in both train and val.
    seen: set[str] = set()
    pool = [r for r in pool if not (r["text"].lower() in seen or seen.add(r["text"].lower()))]

    # Stratified 80/20 train/val split; val picks the decision threshold.
    rng = random.Random(SEED)
    by_label = {0: [], 1: []}
    for r in pool:
        by_label[r["label"]].append(r)
    train, val = [], []
    for rows in by_label.values():
        rng.shuffle(rows)
        cut = int(len(rows) * 0.8)
        train += rows[:cut]
        val += rows[cut:]
    rng.shuffle(train)
    rng.shuffle(val)

    _write("train", train)
    _write("val", val)
    _write("test_deepset", [
        {"text": r["text"], "label": int(r["label"]), "source": "deepset"} for r in deepset["test"]
    ])
    _write("test_jailbreak", [
        {"text": r["prompt"], "label": int(r["type"] == "jailbreak"), "source": "jailbreak"} for r in jail
    ])
    _write("test_pipeline_logs", log_corpus.build("test"))


if __name__ == "__main__":
    main()
