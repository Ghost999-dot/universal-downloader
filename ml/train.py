"""Stage 3: train the dick-vs-dildo (vs neither) head on image-model embeddings.

Reads dataset/labels.csv (written by review.py): two columns `crop,label`,
label in {dick, dildo, neither}. Embeds each crop (once: see embed_cached), trains a
logistic-regression head, reports accuracy + confusion on videos held out from
training, saves the head to model/dick_vs_dildo.joblib and metrics to
model/metrics.json.
"""
from __future__ import annotations
import csv
import json
import os
import time

import numpy as np

import paths
import embed

MIN_PER_CLASS = 12   # refuse to train a useless model below this
CV_SHUFFLES   = 5    # average this many, so the number doesn't jump between retrains
STRENGTHS     = (0.3, 1.0, 3.0, 10.0, 30.0)   # how closely the head may fit the labels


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


def video_of(crop: str) -> str:
    """Crops are named "<video>__f<frame>_<n>.jpg"."""
    return crop.rsplit("__", 1)[0]


def _classifier(strength: float = 1.0):
    from sklearn.linear_model import LogisticRegression
    return LogisticRegression(max_iter=4000, C=strength, class_weight="balanced")


def _folds(y, videos, most: int) -> int:
    return max(2, min(most, *(len(set(videos[y == c].tolist())) for c in set(y.tolist()))))


def pick_strength(X, y, videos, seed: int = 0) -> float:
    """The setting that does best on videos held out from the crops it is given."""
    from sklearn.model_selection import StratifiedGroupKFold
    try:
        split = StratifiedGroupKFold(n_splits=_folds(y, videos, 4), shuffle=True, random_state=seed)
        parts = list(split.split(X, y, videos))

        def score(strength):
            return np.mean([(_classifier(strength).fit(X[a], y[a]).predict(X[b]) == y[b]).mean()
                            for a, b in parts])

        return max(STRENGTHS, key=score)
    except ValueError:          # too few videos to compare settings
        return 1.0


def cross_validate(X, y, videos) -> dict:
    """Accuracy on videos the model has not seen. All crops of one video stay on the same
    side of every split: they look alike, so splitting them up flatters the score. The
    setting is chosen inside each training part, so it can't peek at the test videos."""
    from sklearn.model_selection import StratifiedGroupKFold
    from sklearn.metrics import confusion_matrix

    labels = sorted(set(y.tolist()))
    k = _folds(y, videos, 5)
    scores, matrix = [], 0
    for seed in range(CV_SHUFFLES):
        pred = np.empty_like(y)
        split = StratifiedGroupKFold(n_splits=k, shuffle=True, random_state=seed)
        for train_idx, test_idx in split.split(X, y, videos):
            strength = pick_strength(X[train_idx], y[train_idx], videos[train_idx], seed)
            head = _classifier(strength).fit(X[train_idx], y[train_idx])
            pred[test_idx] = head.predict(X[test_idx])
        scores.append(float((pred == y).mean()))
        matrix = matrix + confusion_matrix(y, pred, labels=labels)
    return {"cv_folds": k, "cv_accuracy": float(np.mean(scores)),
            "confusion": np.rint(matrix / CV_SHUFFLES).astype(int).tolist(),
            "confusion_labels": labels}


def embed_cached(files: list):
    """(image model, the files that could be read, their embeddings). Each crop is run
    through the image model once; the result is kept for later retrains."""
    kind = embed.current()
    store = paths.DATASET_DIR / f"embeddings_{kind}.npz"
    known = {}
    try:
        with np.load(store) as saved:
            known = dict(zip(saved["names"].tolist(), saved["vectors"]))
    except (OSError, KeyError, ValueError):
        pass
    new = [f for f in files if f.name not in known]
    if new:
        print(f"embedding {len(new)} new crops with {kind} ...")
        vectors = embed.embed_paths(new, kind)
        if len(vectors) == len(new):
            known.update(zip((f.name for f in new), vectors))
        else:                   # some didn't open: find out which, one at a time
            for f in new:
                one = embed.embed_paths([f], kind)
                if len(one):
                    known[f.name] = one[0]
    keep = [f for f in files if f.name in known]
    X = np.array([known[f.name] for f in keep])
    tmp = store.with_suffix(".tmp")
    with open(tmp, "wb") as out:
        np.savez(out, names=np.array([f.name for f in keep]), vectors=X)
    os.replace(tmp, store)
    return kind, keep, X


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
    label_of = {p.name: label for p, label in rows}
    kind, kept, X = embed_cached([p for p, _l in rows])
    y = np.array([label_of[p.name] for p in kept])
    videos = np.array([video_of(p.name) for p in kept])
    print("feature matrix:", X.shape)

    metrics = {"counts": dict(counts), "n": int(len(y)), "classes": sorted(set(y.tolist())),
               "videos": len(set(videos.tolist())), "encoder": kind}
    try:
        metrics.update(cross_validate(X, y, videos))
        print(f"accuracy on unseen videos: {metrics['cv_accuracy']:.3f}")
    except Exception as e:
        print("CV skipped:", e)

    clf = _classifier(pick_strength(X, y, videos))
    clf.fit(X, y)
    import joblib
    paths.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump({"clf": clf, "labels": list(clf.classes_),
                 "clip": kind, "trained_at": int(t0)}, paths.MODEL_FILE)
    metrics["trained_at"] = int(t0)
    metrics["elapsed_s"] = round(time.time() - t0, 1)
    paths.save_json(paths.METRICS_FILE, metrics)
    print(f"saved model -> {paths.MODEL_FILE}")
    print(f"metrics -> {paths.METRICS_FILE}")


if __name__ == "__main__":
    main()
