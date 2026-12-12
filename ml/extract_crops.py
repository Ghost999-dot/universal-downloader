"""Stage 1 of the trained classifier: harvest genitalia-candidate crops from a
folder of videos so they can be labelled.

These crops are UNLABELLED — 36k videos are samples, not labels. Label them with
review.py, then train with train.py.

Usage:
  python extract_crops.py                      # default: KushLove999, 1500 videos
  python extract_crops.py --folder "<path>" --max-videos 2000 --frames 10
Resumable: already-processed videos are recorded in dataset/extract_done.txt.
"""
from __future__ import annotations
import argparse
import pathlib
import tempfile
import time

import paths
import detect

DONE_FILE = paths.DATASET_DIR / "extract_done.txt"
META_FILE = paths.DATASET_DIR / "crops_meta.jsonl"


def _load_done() -> set[str]:
    try:
        return set(DONE_FILE.read_text(encoding="utf-8").splitlines())
    except Exception:
        return set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default=str(paths.DOWNLOADS / "KushLove999"))
    ap.add_argument("--max-videos", type=int, default=1500)
    ap.add_argument("--frames", type=int, default=10)
    ap.add_argument("--per-video-cap", type=int, default=6)
    ap.add_argument("--min-score", type=float, default=0.30)
    args = ap.parse_args()

    folder = pathlib.Path(args.folder)
    done = _load_done()
    processed = 0
    saved = 0
    t0 = time.time()
    meta = META_FILE.open("a", encoding="utf-8")
    done_f = DONE_FILE.open("a", encoding="utf-8")
    import json

    try:
        for vid in paths.iter_media(folder):
            if not paths.is_video(vid):
                continue
            key = str(vid)
            if key in done:
                continue
            if processed >= args.max_videos:
                break
            processed += 1

            best = []  # (score, PIL image, det)
            with tempfile.TemporaryDirectory() as td:
                frames = paths.sample_frames(vid, args.frames, pathlib.Path(td))
                for fi, f in enumerate(frames):
                    dets = detect.detect_image(f)
                    for crop, d in detect.candidate_crops(f, dets, min_score=args.min_score):
                        best.append((float(d.get("score", 0)), crop.copy(), d, fi))
            # keep the highest-scoring, most distinct crops for this video
            best.sort(key=lambda t: t[0], reverse=True)
            kept = best[:args.per_video_cap]
            stem = "".join(c if c.isalnum() else "_" for c in vid.stem)[:60]
            for idx, (score, crop, d, fi) in enumerate(kept):
                name = f"{stem}__f{fi:02d}_{idx}.jpg"
                dst = paths.CROPS_DIR / name
                try:
                    crop.convert("RGB").save(dst, "JPEG", quality=90)
                    meta.write(json.dumps({
                        "crop": name, "video": key, "frame": fi,
                        "class": d.get("class"), "score": round(score, 4),
                        "box": d.get("box"),
                    }) + "\n")
                    saved += 1
                except Exception:
                    pass
            for _s, crop, _d, _fi in best:
                try:
                    crop.close()
                except Exception:
                    pass

            done_f.write(key + "\n")
            if processed % 25 == 0:
                meta.flush(); done_f.flush()
                rate = processed / max(1e-6, time.time() - t0)
                print(f"  {processed} videos | {saved} crops | {rate:.1f} vid/s", flush=True)
    finally:
        meta.close(); done_f.close()

    print(f"DONE: {processed} videos processed, {saved} crops in {paths.CROPS_DIR}")
    print("Next: label them ->  python review.py   (then)  python train.py")


if __name__ == "__main__":
    main()
