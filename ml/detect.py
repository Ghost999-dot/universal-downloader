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

MALE_EXPOSED   = "MALE_GENITALIA_EXPOSED"
FEMALE_EXPOSED = "FEMALE_GENITALIA_EXPOSED"
ANUS_EXPOSED   = "ANUS_EXPOSED"
# boxes worth cropping as classifier candidates (phallic / insertion regions)
CANDIDATE_CLASSES = {MALE_EXPOSED, FEMALE_EXPOSED}
# labels we record as presence tags
PRESENCE_CLASSES = {
    MALE_EXPOSED, FEMALE_EXPOSED, ANUS_EXPOSED,
    "FEMALE_BREAST_EXPOSED", "BUTTOCKS_EXPOSED",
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
