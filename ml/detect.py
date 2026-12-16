"""NudeNet detection wrapper.

NudeNet 3.4.2 emits boxes as [x, y, w, h] (top-left + size) with a `class`
label and `score`. We care about:
  * presence labels  -> quick tags for the triage UI
  * genitalia boxes  -> crops fed to the dick-vs-dildo classifier

NudeNet has NO "dildo" class. A dildo is typically boxed as MALE_GENITALIA_EXPOSED
(phallic shape) or shows up in a FEMALE_GENITALIA_EXPOSED region during
penetration, or is missed. So "MALE_GENITALIA_EXPOSED present" means
"a penis-shaped thing is on screen" — the trained head is what separates a real
penis from a toy.
"""
from __future__ import annotations
import functools
import pathlib
from PIL import Image

import paths

MALE_EXPOSED   = "MALE_GENITALIA_EXPOSED"
FEMALE_EXPOSED = "FEMALE_GENITALIA_EXPOSED"
ANUS_EXPOSED   = "ANUS_EXPOSED"
# boxes worth cropping as classifier candidates (phallic / insertion regions)
CANDIDATE_CLASSES = {MALE_EXPOSED, FEMALE_EXPOSED}
# labels we record as presence tags
PRESENCE_CLASSES = {
    MALE_EXPOSED, FEMALE_EXPOSED, ANUS_EXPOSED,
    "FEMALE_BREAST_EXPOSED", "BUTTOCKS_EXPOSED", "FEET_EXPOSED",
}


@functools.lru_cache(maxsize=1)
def _detector():
    from nudenet import NudeDetector
    return NudeDetector(inference_resolution=320)


def detect_image(path) -> list[dict]:
    try:
        return _detector().detect(str(path))
    except Exception:
        return []


def presence(dets: list[dict], min_score: float = 0.35) -> dict:
    """Return {label: best_score} for interesting exposed classes."""
    out: dict[str, float] = {}
    for d in dets:
        c = d.get("class"); s = float(d.get("score", 0))
        if c in PRESENCE_CLASSES and s >= min_score:
            out[c] = max(out.get(c, 0.0), s)
    return out


# ── second opinion: EraX-NSFW (YOLO11, Apache 2.0), converted to ONNX ─────
# Asked only about clips where NudeNet finds no male genitalia in any frame. It catches
# a good share of the toys NudeNet misses. One frame alone is mostly noise, so it must
# see something in two.
# The small model keeps tagging quick; learning from picks touches few clips, so it can
# afford the bigger one, which finds more.
ERAX_FAST       = paths.MODEL_DIR / "erax" / "erax_nsfw_yolo11n.onnx"
ERAX_CAREFUL    = paths.MODEL_DIR / "erax" / "erax_nsfw_yolo11m.onnx"
ERAX_MIN_SCORE  = 0.2
ERAX_MIN_FRAMES = 2
_ERAX_PENIS     = 3       # class order: anus, make_love, nipple, penis, vagina
_ERAX_SIZE      = 640


def erax_file(careful: bool = False):
    return ERAX_CAREFUL if careful and ERAX_CAREFUL.exists() else ERAX_FAST


@functools.lru_cache(maxsize=2)
def _erax(careful: bool):
    """The model, or None when its file isn't there (everything then works as before)."""
    model = erax_file(careful)
    if not model.exists():
        return None
    import onnxruntime as ort
    return ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])


def erax_box(path, careful: bool = False) -> dict | None:
    """EraX's best find in one frame, in the same shape as a NudeNet detection."""
    model = _erax(careful)
    if model is None:
        return None
    import numpy as np
    try:
        im = Image.open(path).convert("RGB")
    except Exception:
        return None
    # letterbox to a square: scale the long side, pad the rest with grey
    scale = _ERAX_SIZE / max(im.size)
    w, h = round(im.width * scale), round(im.height * scale)
    left, top = (_ERAX_SIZE - w) // 2, (_ERAX_SIZE - h) // 2
    canvas = Image.new("RGB", (_ERAX_SIZE, _ERAX_SIZE), (114, 114, 114))
    canvas.paste(im.resize((w, h), Image.BILINEAR), (left, top))
    x = (np.asarray(canvas, np.float32) / 255.0).transpose(2, 0, 1)[None]
    out = model.run(None, {model.get_inputs()[0].name: x})[0][0]     # (4 + classes, anchors)
    scores = out[4 + _ERAX_PENIS]
    best = int(scores.argmax())
    if scores[best] < ERAX_MIN_SCORE:
        return None
    cx, cy, bw, bh = (float(v) for v in out[:4, best])
    box = [round((cx - bw / 2 - left) / scale), round((cy - bh / 2 - top) / scale),
           round(bw / scale), round(bh / scale)]
    return {"class": MALE_EXPOSED, "score": float(scores[best]), "box": box}


def second_opinion_crops(frames, careful: bool = False) -> list:
    """[(crop, detection, frame index)] from EraX, or nothing unless enough frames agree."""
    hits = [(i, f, d) for i, f in enumerate(frames) if (d := erax_box(f, careful))]
    if len(hits) < ERAX_MIN_FRAMES:
        return []
    return [(crop.copy(), det, i) for i, frame, det in hits
            for crop, _d in candidate_crops(frame, [det], min_score=ERAX_MIN_SCORE)]


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def candidate_crops(path, dets, pad: float = 0.18, min_score: float = 0.35,
                    min_px: int = 24):
    """Yield (PIL.Image, det) for each genitalia-candidate box, with padding.

    Crops are returned as RGB PIL images; caller is responsible for closing the
    source image (we open it once here and copy each crop out).
    """
    boxes = [d for d in dets
             if d.get("class") in CANDIDATE_CLASSES and float(d.get("score", 0)) >= min_score]
    if not boxes:
        return
    try:
        src = Image.open(path).convert("RGB")
    except Exception:
        return
    W, H = src.size
    try:
        for d in boxes:
            x, y, w, h = d["box"]
            px, py = int(w * pad), int(h * pad)
            l = _clamp(int(x - px), 0, W)
            t = _clamp(int(y - py), 0, H)
            r = _clamp(int(x + w + px), 0, W)
            b = _clamp(int(y + h + py), 0, H)
            if (r - l) < min_px or (b - t) < min_px:
                continue
            yield src.crop((l, t, r, b)), d
    finally:
        src.close()
