"""Batch-tag every video under a folder, in parallel, resumably.

A file is considered done when its `<file>.tags.json` sidecar exists. Rebuilds
the central index periodically so the Library face updates while it runs.

  python tag_folder.py                       # tag all of downloads/videos
  python tag_folder.py --folder "<path>" --workers 4 --frames 5
  python tag_folder.py --watch               # keep running, tag new files as they land
"""
from __future__ import annotations
import argparse
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import paths


def _needs_tag(path) -> bool:
    side = str(path) + ".tags.json"
    return not os.path.exists(side)


def _worker(path_str: str, frames: int):
    # runs in a child process: its own ONNX sessions
    import tagger
    try:
        t = tagger.tag_file(path_str, frames=frames)
        d = t.get("dick", {})
        return (path_str, True, bool(d.get("present")), float(d.get("score", 0)))
    except Exception as e:
        return (path_str, False, False, str(e))


def _collect(folder):
    vids = []
    for p in paths.iter_media(folder):
        if paths.is_video(p) and _needs_tag(p):
            vids.append(str(p))
    return vids


def run_once(folder, workers, frames):
    vids = _collect(folder)
    if not vids:
        return 0
    print(f"tagging {len(vids)} untagged videos with {workers} workers ...", flush=True)
    done = 0
    hits = 0
    t0 = time.time()
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_worker, v, frames) for v in vids]
        for fut in as_completed(futs):
            path_str, ok, present, score = fut.result()
            done += 1
            if ok and present:
                hits += 1
            if done % 50 == 0:
                rate = done / max(1e-6, time.time() - t0)
                print(f"  {done}/{len(vids)} | dick-hits={hits} | {rate:.1f}/s", flush=True)
                import build_index
                build_index.build()
    import build_index
    o = build_index.build()
    print(f"pass complete: {done} tagged, {hits} flagged dick, index={o['count']}", flush=True)
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default=str(paths.DOWNLOADS))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--frames", type=int, default=5)
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--interval", type=int, default=30)
    args = ap.parse_args()
    import pathlib
    folder = pathlib.Path(args.folder)

    if args.watch:
        print(f"watching {folder} (every {args.interval}s) ... Ctrl+C to stop", flush=True)
        while True:
            try:
                run_once(folder, args.workers, args.frames)
            except Exception as e:
                print("pass error:", e, flush=True)
            time.sleep(args.interval)
    else:
        run_once(folder, args.workers, args.frames)


if __name__ == "__main__":
    main()
