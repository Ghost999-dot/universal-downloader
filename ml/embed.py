"""Image model for the checker: crop -> embedding, via onnxruntime (torch-free).

Two are known. SigLIP is used once its file is there (it scored clearly higher on videos
held out from training); CLIP ViT-B/32 otherwise. A trained checker only works with the
image model it learned from, so it records the name and the tagger asks for that one.
Output is L2-normalised so a plain linear head behaves well.
"""
from __future__ import annotations
import numpy as np
from PIL import Image

import paths

CLIP   = "vitb32-512"
SIGLIP = "siglip-b16-224"
_SIZE  = 224

_ENCODERS = {
    # shorter side to 224 then centre crop, CLIP's own colour statistics
    CLIP: {"file": "clip_vision.onnx", "output": "image_embeds", "dim": 512, "crop": True,
           "mean": (0.48145466, 0.4578275, 0.40821073), "std": (0.26862954, 0.26130258, 0.27577711)},
    # squashed to 224 x 224, -1..1
    SIGLIP: {"file": "siglip/vision_model.onnx", "output": "pooler_output", "dim": 768, "crop": False,
             "mean": (0.5, 0.5, 0.5), "std": (0.5, 0.5, 0.5)},
}
_sessions: dict = {}


def current() -> str:
    """The image model new training should use."""
    return SIGLIP if (paths.MODEL_DIR / _ENCODERS[SIGLIP]["file"]).exists() else CLIP


def _session(kind: str):
    if kind not in _sessions:
        import onnxruntime as ort
        model = paths.MODEL_DIR / _ENCODERS[kind]["file"]
        if not model.exists():
            raise FileNotFoundError(f"image model missing at {model} — run fetch_clip.py")
        so = ort.SessionOptions()
        so.intra_op_num_threads = 0  # let ORT pick
        _sessions[kind] = ort.InferenceSession(str(model), sess_options=so,
                                               providers=["CPUExecutionProvider"])
    return _sessions[kind]


def preprocess(img: Image.Image, kind: str) -> np.ndarray:
    spec = _ENCODERS[kind]
    img = img.convert("RGB")
    if spec["crop"]:
        w, h = img.size
        if w <= h:
            nw, nh = _SIZE, max(_SIZE, round(h * _SIZE / w))
        else:
            nh, nw = _SIZE, max(_SIZE, round(w * _SIZE / h))
        img = img.resize((nw, nh), Image.BICUBIC)
        left, top = (nw - _SIZE) // 2, (nh - _SIZE) // 2
        img = img.crop((left, top, left + _SIZE, top + _SIZE))
    else:
        img = img.resize((_SIZE, _SIZE), Image.BICUBIC)
    arr = np.asarray(img, np.float32).transpose(2, 0, 1) / 255.0          # CHW
    mean = np.array(spec["mean"], np.float32).reshape(3, 1, 1)
    std = np.array(spec["std"], np.float32).reshape(3, 1, 1)
    return ((arr - mean) / std).astype(np.float32)


def embed_images(imgs: list, kind: str | None = None, batch: int = 16) -> np.ndarray:
    kind = kind or current()
    spec = _ENCODERS[kind]
    vecs = []
    for i in range(0, len(imgs), batch):
        x = np.stack([preprocess(im, kind) for im in imgs[i:i + batch]])
        vecs.append(_session(kind).run([spec["output"]], {"pixel_values": x})[0])
    if not vecs:
        return np.zeros((0, spec["dim"]), np.float32)
    e = np.concatenate(vecs, 0).astype(np.float32)
    e /= (np.linalg.norm(e, axis=1, keepdims=True) + 1e-8)
    return e


def embed_paths(files: list, kind: str | None = None) -> np.ndarray:
    """Embeddings for the files that open; unreadable ones are left out."""
    imgs = []
    for f in files:
        try:
            imgs.append(Image.open(f).convert("RGB"))
        except Exception:
            pass
    try:
        return embed_images(imgs, kind)
    finally:
        for im in imgs:
            try:
                im.close()
            except Exception:
                pass
