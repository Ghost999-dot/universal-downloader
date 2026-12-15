"""Active learning from in-app triage.

The user taps real / dildo / none on a clip in the previewer. The app appends a
line to ml/user_labels.jsonl:  {"rel": "...", "label": "real|dildo|none", "ts": N}

This script turns those video-level judgements into crop-level training rows the
existing train.py understands, then retrains the head once enough accumulate:

  real  -> crops of the MALE_GENITALIA region labelled  "dick"
  dildo -> crops of the MALE_GENITALIA region labelled  "dildo"
  none  -> any MALE_GENITALIA false-positive crops labelled "neither"

So the checker grows straight from normal triage — no separate labelling chore.

Run modes:
  python learn.py --process          # drain pending labels, retrain if enough new rows
  python learn.py --process --train  # drain, then force a retrain regardless of threshold

Single-instance guarded by a lock file so rapid taps don't race on labels.csv.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import os
import pathlib
import tempfile
import time

import paths
import detect

USER_LABELS = paths.ML_DIR / "user_labels.jsonl"
LEARN_STATE = paths.DATASET_DIR / "learn_state.json"     # {rel: label} already materialised
LOCK_FILE   = paths.DATASET_DIR / "learn.lock"
UNTRAINED   = paths.DATASET_DIR / "untrained.json"       # crops added since the last retrain

RETRAIN_EVERY = 10          # retrain once this many new crops have added up (train.py still gates quality)
FRAMES        = 8           # frames sampled per labelled video
PER_VIDEO_CAP = 6           # max crops kept per video
CHECKPOINT    = 25          # save progress after this many clips
MIN_SCORE     = 0.25        # NudeNet score floor for a candidate crop

_LABEL_TO_CLASS = {"real": "dick", "dildo": "dildo", "none": "neither"}


# ── tiny single-instance lock (stale after 10 min) ───────────────────────────
def _acquire_lock() -> bool:
    try:
        if LOCK_FILE.exists() and (time.time() - LOCK_FILE.stat().st_mtime) < 600:
            return False
    except Exception:
        pass
    try:
        LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except Exception:
        return False


def _release_lock():
    try:
        LOCK_FILE.unlink()
    except Exception:
        pass


def _rel_prefix(rel: str) -> str:
    return "user_" + hashlib.sha1(rel.encode("utf-8")).hexdigest()[:10]


def _latest_labels() -> dict:
    """Collapse the append-only jsonl to the most recent label per rel."""
    out = {}
    if not USER_LABELS.exists():
        return out
    try:
        with USER_LABELS.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                rel = d.get("rel"); lab = (d.get("label") or "").lower()
                if rel and lab in _LABEL_TO_CLASS:
                    out[rel] = lab
    except Exception:
        pass
    return out


def _read_csv_rows() -> list[dict]:
    rows = []
    if paths.LABELS_CSV.exists():
        try:
            with paths.LABELS_CSV.open(encoding="utf-8", newline="") as f:
                rows = [r for r in csv.DictReader(f) if r.get("crop")]
        except Exception:
            rows = []
    return rows


def _write_csv_rows(rows: list[dict]):
    tmp = paths.LABELS_CSV.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["crop", "label"])
        w.writeheader()
        for r in rows:
            w.writerow({"crop": r["crop"], "label": r["label"]})
    os.replace(tmp, paths.LABELS_CSV)


def _extract_crops_for(rel: str, cls: str) -> list[str]:
    """Sample frames from the video and save MALE_GENITALIA candidate crops.
       Returns the crop filenames saved (relative to CROPS_DIR)."""
    video = paths.DOWNLOADS / rel
    if not video.exists() or not paths.is_video(video):
        return []
    prefix = _rel_prefix(rel)
    saved: list[str] = []
    best = []  # (score, PIL image, frame_idx)
    second = ""
    with tempfile.TemporaryDirectory() as td:
        frames = paths.sample_frames(video, FRAMES, pathlib.Path(td))
        for fi, fp in enumerate(frames):
            dets = detect.detect_image(fp)
            for crop, d in detect.candidate_crops(fp, dets, min_score=MIN_SCORE):
                if d.get("class") == detect.MALE_EXPOSED:
                    best.append((float(d.get("score", 0)), crop.copy(), fi))
        if not best:        # the second detector still finds something to learn from
            best = [(float(d.get("score", 0)), crop, fi)
                    for crop, d, fi in detect.second_opinion_crops(frames, careful=cls != "neither")]
            second = "x" if best else ""
    best.sort(key=lambda t: t[0], reverse=True)
    for idx, (_score, crop, fi) in enumerate(best[:PER_VIDEO_CAP]):
        name = f"{prefix}__f{fi:02d}_{second}{idx}.jpg"
        try:
            crop.convert("RGB").save(paths.CROPS_DIR / name, "JPEG", quality=90)
            saved.append(name)
        except Exception:
            pass
    for _s, crop, _fi in best:
        try:
            crop.close()
        except Exception:
            pass
    return saved


def process(force_train: bool = False) -> dict:
    latest = _latest_labels()
    state = paths.load_json(LEARN_STATE, {}) or {}
    # which rels are new or changed since we last materialised them
    pending = {rel: lab for rel, lab in latest.items() if state.get(rel) != lab}

    rows = _read_csv_rows()
    before_n = len(rows)
    changed = 0
    added = 0

    def save():
        nonlocal added
        _write_csv_rows(rows)
        paths.save_json(LEARN_STATE, state)
        if added:
            stored = (paths.load_json(UNTRAINED, {}) or {}).get("crops", 0)
            paths.save_json(UNTRAINED, {"crops": stored + added})
            added = 0
        if LOCK_FILE.exists():      # still alive: don't let the lock look abandoned
            os.utime(LOCK_FILE)

    for rel, lab in pending.items():
        cls = _LABEL_TO_CLASS[lab]
        prefix = _rel_prefix(rel)
        # drop any previous rows for this rel (handles corrections)
        rows = [r for r in rows if not str(r.get("crop", "")).startswith(prefix)]
        crops = _extract_crops_for(rel, cls)
        for name in crops:
            rows.append({"crop": name, "label": cls})
        added += len(crops)
        state[rel] = lab          # mark done even if 0 crops (don't retry forever)
        changed += 1
        if crops:
            print(f"  {rel} -> {cls}: +{len(crops)} crops", flush=True)
        if changed % CHECKPOINT == 0:
            save()

    if changed:
        save()

    new_rows = len(rows) - before_n
    # retrain? The count is kept on disk: picks usually arrive one per run, and one
    # clip never yields RETRAIN_EVERY crops by itself.
    waiting = (paths.load_json(UNTRAINED, {}) or {}).get("crops", 0)
    labels_present = {r["label"] for r in rows}
    trained = False
    want_train = force_train or (waiting >= RETRAIN_EVERY)
    if want_train and len(labels_present) >= 2:
        try:
            import train
            print("retraining head ...", flush=True)
            train.main()
            trained = True
            paths.save_json(UNTRAINED, {"crops": 0})
        except Exception as e:
            print("train failed:", e, flush=True)

    return {"processed": changed, "new_rows": new_rows,
            "total_rows": len(rows), "classes": sorted(labels_present),
            "trained": trained}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--process", action="store_true")
    ap.add_argument("--train", action="store_true", help="force a retrain afterwards")
    args = ap.parse_args()

    if not _acquire_lock():
        print("another learner is running; pending labels will be picked up by it")
        return
    try:
        # loop so labels added mid-run are still drained in one pass
        total = {"processed": 0, "new_rows": 0}
        for _ in range(20):
            r = process(force_train=args.train)
            total["processed"] += r["processed"]
            total["new_rows"] += r["new_rows"]
            if r["processed"] == 0:
                break
        r["processed_total"] = total["processed"]
        print(json.dumps(r))
    finally:
        _release_lock()


if __name__ == "__main__":
    main()
