"""CLIP ViT-B/32 vision encoder via onnxruntime — image -> 512-d embedding.

Torch-free. Preprocessing matches OpenAI CLIP (resize shorter side to 224 with
bicubic, center-crop 224, scale /255, normalize by CLIP mean/std). Output is the
projected `image_embeds`, L2-normalized so a plain linear/logistic head and
cosine similarity both behave well.
"""
from __future__ import annotations
import numpy as np
from PIL import Image
from paths import MODEL_DIR

CLIP_ONNX = MODEL_DIR / "clip_vision.onnx"
_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32).reshape(3, 1, 1)
_STD  = np.array([0.26862954, 0.26130258, 0.27577711], np.float32).reshape(3, 1, 1)
_SIZE = 224
_sess = None


def _session():
    global _sess
    if _sess is None:
        import onnxruntime as ort
        if not CLIP_ONNX.exists():
            raise FileNotFoundError(
                f"CLIP vision model missing at {CLIP_ONNX} — run fetch_clip.py")
        so = ort.SessionOptions()
        so.intra_op_num_threads = 0  # let ORT pick
        _sess = ort.InferenceSession(str(CLIP_ONNX), sess_options=so,
                                     providers=["CPUExecutionProvider"])
    return _sess


def preprocess(img: Image.Image) -> np.ndarray:
    img = img.convert("RGB")
    w, h = img.size
    if w <= h:
        nw, nh = _SIZE, max(_SIZE, round(h * _SIZE / w))
    else:
        nh, nw = _SIZE, max(_SIZE, round(w * _SIZE / h))
    img = img.resize((nw, nh), Image.BICUBIC)
    left, top = (nw - _SIZE) // 2, (nh - _SIZE) // 2
    img = img.crop((left, top, left + _SIZE, top + _SIZE))
    arr = np.asarray(img, np.float32) / 255.0        # HWC
    arr = arr.transpose(2, 0, 1)                      # CHW
    arr = (arr - _MEAN) / _STD
    return arr.astype(np.float32)


def embed_images(imgs: list[Image.Image], batch: int = 32) -> np.ndarray:
    sess = _session()
    vecs = []
    for i in range(0, len(imgs), batch):
        chunk = imgs[i:i + batch]
        x = np.stack([preprocess(im) for im in chunk]).astype(np.float32)
        out = sess.run(["image_embeds"], {"pixel_values": x})[0]
        vecs.append(out)
    if not vecs:
        return np.zeros((0, 512), np.float32)
    e = np.concatenate(vecs, 0).astype(np.float32)
    e /= (np.linalg.norm(e, axis=1, keepdims=True) + 1e-8)
    return e


def embed_paths(paths: list) -> np.ndarray:
    imgs, keep = [], []
    for p in paths:
        try:
            imgs.append(Image.open(p).convert("RGB")); keep.append(p)
        except Exception:
            pass
    try:
        return embed_images(imgs)
    finally:
        for im in imgs:
            try:
                im.close()
            except Exception:
                pass
