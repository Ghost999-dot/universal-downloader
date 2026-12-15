"""Shared paths and small helpers for the content-tagging / classifier pipeline.

Everything here is deliberately dependency-free (stdlib only) so it can be
imported by any stage without pulling in onnxruntime / sklearn / cv2.
"""
from __future__ import annotations
import json
import os
import pathlib
import subprocess
import sys
import tempfile

# ── Roots ────────────────────────────────────────────────────────────────
ML_DIR      = pathlib.Path(__file__).resolve().parent          # ...\UNI\ml
APP_DIR     = ML_DIR.parent                                     # ...\UNI
DOWNLOADS   = APP_DIR / "downloads" / "videos"
FFMPEG      = APP_DIR / "ffmpeg.exe"                            # bundled with the app
FFPROBE     = APP_DIR / "ffprobe.exe"                           # may or may not exist

DATASET_DIR = ML_DIR / "dataset"
CROPS_DIR   = DATASET_DIR / "crops"                            # extracted genitalia crops
LABELS_AUTO = DATASET_DIR / "labels_auto.csv"                 # CLIP zero-shot guesses
LABELS_CSV  = DATASET_DIR / "labels.csv"                       # human-confirmed labels
MODEL_DIR   = ML_DIR / "model"
MODEL_FILE  = MODEL_DIR / "dick_vs_dildo.joblib"              # trained sklearn head
METRICS_FILE= MODEL_DIR / "metrics.json"

# Where tags are written for each downloaded media file: a sidecar next to the
# file (<file>.tags.json) plus one central index for fast UI lookups.
TAGS_INDEX  = ML_DIR / "tags_index.json"
TAG_PROGRESS = ML_DIR / "tag_progress.json"     # what the running pass is doing, for the app

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".ts", ".flv"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

for d in (DATASET_DIR, CROPS_DIR, MODEL_DIR):
    d.mkdir(parents=True, exist_ok=True)


def is_video(p: pathlib.Path) -> bool:
    return p.suffix.lower() in VIDEO_EXTS


def is_image(p: pathlib.Path) -> bool:
    return p.suffix.lower() in IMAGE_EXTS


def iter_media(folder: pathlib.Path):
    """Yield every media file under `folder`, recursively."""
    for root, _dirs, files in os.walk(folder):
        for name in files:
            p = pathlib.Path(root) / name
            if is_video(p) or is_image(p):
                yield p


def video_duration(path: pathlib.Path) -> float:
    """Seconds, via ffprobe if present else ffmpeg -i parse; 0.0 if unknown."""
    if FFPROBE.exists():
        try:
            out = subprocess.run(
                [str(FFPROBE), "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=30)
            return float(out.stdout.strip() or 0.0)
        except Exception:
            return 0.0
    # Fallback: parse ffmpeg -i stderr "Duration: HH:MM:SS.xx"
    try:
        out = subprocess.run([str(FFMPEG), "-i", str(path)],
                             capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=30)
        import re
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", out.stderr)
        if m:
            h, mnt, s = m.groups()
            return int(h) * 3600 + int(mnt) * 60 + float(s)
    except Exception:
        pass
    return 0.0


def sample_frames(path: pathlib.Path, n: int, out_dir: pathlib.Path) -> list[pathlib.Path]:
    """Extract up to `n` evenly-spaced JPEG frames from a video into out_dir.

    Returns the frame paths actually written. Uses the bundled ffmpeg so we
    don't depend on cv2 being able to decode every weird codec.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = video_duration(path)
    stamps = []
    if dur and dur > 0:
        # skip the very start/end (intros, black frames)
        lo, hi = 0.06 * dur, 0.94 * dur
        if n == 1:
            stamps = [0.5 * dur]
        else:
            step = (hi - lo) / (n - 1)
            stamps = [lo + i * step for i in range(n)]
    else:
        # unknown duration: grab a few early frames by frame index instead
        stamps = [None] * n

    written = []
    for i, t in enumerate(stamps):
        dst = out_dir / f"f{i:02d}.jpg"
        if t is None:
            cmd = [str(FFMPEG), "-y", "-i", str(path),
                   "-vf", f"select=eq(n\\,{i*30})", "-vframes", "1", str(dst)]
        else:
            cmd = [str(FFMPEG), "-y", "-ss", f"{t:.3f}", "-i", str(path),
                   "-frames:v", "1", "-q:v", "3", str(dst)]
        try:
            subprocess.run(cmd, capture_output=True, timeout=60)
            if dst.exists() and dst.stat().st_size > 0:
                written.append(dst)
        except Exception:
            continue
    return written


def load_json(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: pathlib.Path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
