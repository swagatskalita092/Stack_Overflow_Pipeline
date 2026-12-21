"""Fine-tune a small multilingual transformer as the injection guard.

distilbert-base-multilingual-cased: small enough to train on a laptop CPU,
and multilingual because the training data and the threat include German.

    python guard_model/train.py            # writes guard_model/artifacts/model
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import DataLoader
from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup

from metrics import load

BASE_MODEL = "distilbert-base-multilingual-cased"
OUT = Path(__file__).parent / "artifacts" / "model"
SEED = 7
MAX_LEN = 256
EPOCHS = 3
BATCH = 16
LR = 3e-5


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def batches(tok, rows, shuffle):
    def collate(batch):
        enc = tok([r["text"] for r in batch], truncation=True, max_length=MAX_LEN,
                  padding=True, return_tensors="pt")
        enc["labels"] = torch.tensor([r["label"] for r in batch])
        return enc
    return DataLoader(rows, batch_size=BATCH, shuffle=shuffle, collate_fn=collate)


def main() -> None:
    set_seed(SEED)
    torch.set_num_threads(max(1, torch.get_num_threads()))
    tok = AutoTokenizer.from_pretrained(BASE_MODEL)
    model = AutoModelForSequenceClassification.from_pretrained(BASE_MODEL, num_labels=2)

    train = load("train")
    # Class weights: injections are the minority class.
    pos = sum(r["label"] for r in train)
    weights = torch.tensor([len(train) / (2 * (len(train) - pos)), len(train) / (2 * pos)], dtype=torch.float)
    loss_fn = torch.nn.CrossEntropyLoss(weight=weights)

    loader = batches(tok, train, shuffle=True)
    opt = torch.optim.AdamW(model.parameters(), lr=LR, weight_decay=0.01)
    total = len(loader) * EPOCHS
    sched = get_linear_schedule_with_warmup(opt, int(0.1 * total), total)

    log = []
    start = time.time()
    model.train()
    for epoch in range(EPOCHS):
        running = 0.0
        for step, batch in enumerate(loader):
            labels = batch.pop("labels")
            out = model(**batch)
            loss = loss_fn(out.logits, labels)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
            running += loss.item()
        avg = running / len(loader)
        log.append({"epoch": epoch + 1, "train_loss": round(avg, 4), "elapsed_s": round(time.time() - start)})
        print(log[-1], flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(OUT)
    tok.save_pretrained(OUT)
    (OUT.parent / "train_log.json").write_text(json.dumps({
        "base_model": BASE_MODEL, "epochs": EPOCHS, "batch": BATCH, "lr": LR,
        "max_len": MAX_LEN, "seed": SEED, "train_rows": len(train), "history": log,
    }, indent=2))


if __name__ == "__main__":
    main()
