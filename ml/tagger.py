"""Tag one media file: presence labels (NudeNet) + dick/dildo call (trained head
if present). Writes a sidecar `<file>.tags.json`. Safe to run many in parallel —
each writes only its own sidecar; build_index.py assembles the central index.

tag dict schema:
{
  "path": "<abs>", "rel": "videos/Creator/clip.mp4", "kind": "video|image",
  "size": 12345, "mtime": 1699999999, "duration": 42.0, "frames": 5,
  "labels": {"MALE_GENITALIA_EXPOSED": 0.82, ...},   # best score per label across frames
  "dick":  {"present": true, "score": 0.91, "source": "model|nudenet"},
  "dildo": {"present": false, "score": 0.12},
  "model": "vitb32+logreg@<ts>" | null,
  "tagged_at": <int>, "ver": 1
}
"""
from __future__ import annotations
import argparse
import functools
import pathlib
import tempfile
import time

import paths
import detect

DICK_THR = 0.55     # P(dick) over candidate crops to call "has an actual dick"
DILDO_THR = 0.55


@functools.lru_cache(maxsize=1)
def _model():
    if not paths.MODEL_FILE.exists():
        return None
    try:
        import joblib
        return joblib.load(paths.MODEL_FILE)
    except Exception:
        return None


def _rel(path: pathlib.Path) -> str:
    try:
        return str(path.resolve().relative_to(paths.DOWNLOADS.resolve())).replace("\\", "/")
    except Exception:
        return path.name


def sidecar_for(path: pathlib.Path) -> pathlib.Path:
    return path.with_suffix(path.suffix + ".tags.json")


def tag_file(path, frames: int = 5, force: bool = False) -> dict:
    path = pathlib.Path(path)
    side = sidecar_for(path)
    if side.exists() and not force:
        existing = paths.load_json(side, None)
        if existing:
            return existing

    if not path.exists():
        raise FileNotFoundError(path)       # deleted since the list was made

    model = _model()
    labels: dict[str, float] = {}
    crops = []  # (PIL image, det)
    finder = None

    if paths.is_video(path):
        kind = "video"
        with tempfile.TemporaryDirectory() as td:
            fr = paths.sample_frames(path, frames, pathlib.Path(td))
            nframes = len(fr)
            for f in fr:
                dets = detect.detect_image(f)
                for k, s in detect.presence(dets).items():
                    labels[k] = max(labels.get(k, 0.0), s)
                for crop, d in detect.candidate_crops(f, dets):
                    if d.get("class") == detect.MALE_EXPOSED:
                        crops.append(crop.copy())
            if not crops and model is not None:     # nothing seen: ask the second detector
                crops = [crop for crop, _d, _i in detect.second_opinion_crops(fr)]
                if crops:
                    finder = "erax"
    else:
        kind = "image"
        nframes = 1
        dets = detect.detect_image(path)
        for k, s in detect.presence(dets).items():
            labels[k] = max(labels.get(k, 0.0), s)
        for crop, d in detect.candidate_crops(path, dets):
            if d.get("class") == detect.MALE_EXPOSED:
                crops.append(crop.copy())

    # dick / dildo decision
    dick = {"present": False, "score": 0.0, "source": "nudenet"}
    dildo = {"present": False, "score": 0.0}
    if crops and model is not None:
        try:
            import embed
            X = embed.embed_images(crops, model.get("clip"))
            proba = model["clf"].predict_proba(X)
            lab = list(model["clf"].classes_)
            di = lab.index("dick") if "dick" in lab else None
            do = lab.index("dildo") if "dildo" in lab else None
            if di is not None:
                dick = {"present": bool(proba[:, di].max() >= DICK_THR),
                        "score": round(float(proba[:, di].max()), 4), "source": "model"}
            if do is not None:
                dildo = {"present": bool(proba[:, do].max() >= DILDO_THR),
                         "score": round(float(proba[:, do].max()), 4)}
        except Exception:
            model = None
    if model is None and crops:
        # no trained head yet: fall back to "phallic region present" = maybe a dick
        best = max(labels.get(detect.MALE_EXPOSED, 0.0), 0.0)
        dick = {"present": bool(best > 0), "score": round(best, 4), "source": "nudenet"}

    for c in crops:
        try:
            c.close()
        except Exception:
            pass

    try:
        st = path.stat()
        size, mtime = st.st_size, int(st.st_mtime)
    except Exception:
        size, mtime = 0, 0

    tag = {
        "path": str(path), "rel": _rel(path), "kind": kind,
        "size": size, "mtime": mtime,
        "duration": round(paths.video_duration(path), 1) if kind == "video" else 0,
        "frames": nframes,
        "labels": {k: round(v, 4) for k, v in labels.items()},
        "dick": dick, "dildo": dildo,
        "model": (f"{model.get('clip')}+logreg@{model['trained_at']}" if model else None),
        "tagged_at": int(time.time()), "ver": 1,
        "feet_checked": True,       # the labels above include bare feet
    }
    if finder:
        tag["finder"] = finder      # which detector found what the checker judged
    if not path.exists():
        raise FileNotFoundError(path)       # deleted while it was being looked at
    # tagging again must not undo a pick the user made, even one made while this ran
    current = paths.load_json(side, None) if side.exists() else None
    if current and current.get("user_label"):
        return current
    try:
        paths.save_json(side, tag)
    except Exception:
        pass
    return tag


def look_for_feet(path, frames: int = 5):
    """Add bare feet to a clip tagged before they were recorded. Nothing else in its tag
    file changes: not the verdicts, not the user's mark."""
    path = pathlib.Path(path)
    side = sidecar_for(path)
    tag = paths.load_json(side, None)
    if not tag or tag.get("feet_checked"):
        return tag
    best = 0.0
    with tempfile.TemporaryDirectory() as td:
        fr = paths.sample_frames(path, frames, pathlib.Path(td))
        if not fr:
            raise OSError(f"no frames from {path}")
        for f in fr:
            best = max(best, detect.presence(detect.detect_image(f)).get("FEET_EXPOSED", 0.0))
    if not path.exists():
        raise FileNotFoundError(path)
    tag = paths.load_json(side, None) or tag        # a mark may have landed meanwhile
    if best:
        tag.setdefault("labels", {})["FEET_EXPOSED"] = round(best, 4)
    tag["feet_checked"] = True
    paths.save_json(side, tag)
    return tag


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--frames", type=int, default=5)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    for f in args.files:
        t = tag_file(f, frames=args.frames, force=args.force)
        print(t["rel"], "dick=%s(%.2f)" % (t["dick"]["present"], t["dick"]["score"]),
              "labels=", list(t["labels"]))


if __name__ == "__main__":
    main()
