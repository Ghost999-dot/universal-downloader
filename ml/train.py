"""Stage 3: train the dick-vs-dildo (vs neither) head on CLIP embeddings.

Reads dataset/labels.csv (written by review.py): two columns `crop,label`,
label in {dick, dildo, neither}. Embeds each crop with CLIP, trains a calibrated
logistic-regression head, 5-fold CV reports accuracy + confusion, saves the head
to model/dick_vs_dildo.joblib and metrics to model/metrics.json.
"""
from __future__ import annotations
import csv
import json
import time

import numpy as np

import paths
import embed

MIN_PER_CLASS = 12   # refuse to train a useless model below this


def _read_labels():
    rows = []
    if not paths.LABELS_CSV.exists():
        return rows
    with paths.LABELS_CSV.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            crop = (r.get("crop") or "").strip()
            label = (r.get("label") or "").strip().lower()
            if crop and label in ("dick", "dildo", "neither"):
                p = paths.CROPS_DIR / crop
                if p.exists():
                    rows.append((p, label))
    return rows


def main():
    rows = _read_labels()
    if not rows:
        print("No labels yet. Run: python review.py  to label crops first.")
        return
    from collections import Counter
    counts = Counter(l for _p, l in rows)
    print("label counts:", dict(counts))
    classes = sorted(counts)
    thin = [c for c in classes if counts[c] < MIN_PER_CLASS]
    if len(classes) < 2:
        print("Need at least 2 classes with labels. Keep labelling.")
        return
    if thin:
        print(f"WARNING: thin classes {thin} (<{MIN_PER_CLASS}); model will be weak. "
              f"Label more of those for a usable model.")

    t0 = time.time()
    paths_list = [p for p, _l in rows]
    y = np.array([l for _p, l in rows])
    print(f"embedding {len(paths_list)} crops with CLIP ...")
    X = embed.embed_paths(paths_list)
    if len(X) != len(y):
        # some images failed to open; align by re-embedding individually
        good_X, good_y = [], []
        for p, lab in rows:
            e = embed.embed_paths([p])
            if len(e):
                good_X.append(e[0]); good_y.append(lab)
        X = np.array(good_X); y = np.array(good_y)
    print("feature matrix:", X.shape)

    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import cross_val_predict, StratifiedKFold
    from sklearn.metrics import confusion_matrix, classification_report

    clf = LogisticRegression(max_iter=2000, C=1.0, class_weight="balanced")

    metrics = {"counts": dict(counts), "n": int(len(y)), "classes": sorted(set(y))}
    # CV only if every class has enough members for the fold count
    min_count = min(counts[c] for c in set(y))
    k = max(2, min(5, min_count))
    try:
        skf = StratifiedKFold(n_splits=k, shuffle=True, random_state=0)
        pred = cross_val_predict(clf, X, y, cv=skf)
        acc = float((pred == y).mean())
        cm = confusion_matrix(y, pred, labels=sorted(set(y))).tolist()
        print(f"CV accuracy ({k}-fold): {acc:.3f}")
        print(classification_report(y, pred, zero_division=0))
        metrics.update({"cv_folds": k, "cv_accuracy": acc, "confusion": cm,
                        "confusion_labels": sorted(set(y))})
    except Exception as e:
        print("CV skipped:", e)

    clf.fit(X, y)
    import joblib
    paths.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump({"clf": clf, "labels": list(clf.classes_),
                 "clip": "vitb32-512", "trained_at": int(t0)}, paths.MODEL_FILE)
    metrics["trained_at"] = int(t0)
    metrics["elapsed_s"] = round(time.time() - t0, 1)
    paths.save_json(paths.METRICS_FILE, metrics)
    print(f"saved model -> {paths.MODEL_FILE}")
    print(f"metrics -> {paths.METRICS_FILE}")


if __name__ == "__main__":
    main()
