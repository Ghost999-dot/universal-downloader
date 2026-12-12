"""Download the CLIP ViT-B/32 vision encoder ONNX (once) into ml/model/.

Reputable source: Hugging Face `Xenova/clip-vit-base-patch32` (ONNX exports used
by transformers.js). ~352 MB fp32; a quantized fallback is tried if the full
model is unavailable.
"""
from __future__ import annotations
import shutil
import sys
import urllib.request
from paths import MODEL_DIR

DST = MODEL_DIR / "clip_vision.onnx"
URLS = [
    "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model.onnx",
    "https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx",
]


def ensure() -> bool:
    if DST.exists() and DST.stat().st_size > 1_000_000:
        return True
    DST.parent.mkdir(parents=True, exist_ok=True)
    for u in URLS:
        try:
            print("fetching", u)
            req = urllib.request.Request(u, headers={"User-Agent": "ud-ml/1.0"})
            with urllib.request.urlopen(req, timeout=180) as r, open(DST, "wb") as f:
                shutil.copyfileobj(r, f, length=1 << 20)
            print("saved %.1f MB" % (DST.stat().st_size / 1e6))
            return True
        except Exception as e:
            print("  fail:", e)
    return False


if __name__ == "__main__":
    sys.exit(0 if ensure() else 1)
