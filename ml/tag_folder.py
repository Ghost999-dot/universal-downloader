"""Batch-tag every video under a folder, in parallel, resumably.

A file is considered done when its `<file>.tags.json` sidecar exists. Adds to
the central index as it goes so the Library face updates while it runs, and
rebuilds it from every sidecar at the first batch and at the end.

  python tag_folder.py                       # tag all of downloads/videos
  python tag_folder.py --folder "<path>" --workers 4 --frames 5
  python tag_folder.py --watch               # keep running, tag new files as they land
  python tag_folder.py --recheck             # redo old answers the newer checker may change
  python tag_folder.py --feet                # add bare feet to clips tagged before that was kept
"""
from __future__ import annotations
import argparse
import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import paths

PROGRESS_EVERY = 1.0        # seconds between progress writes
RECENT_KEPT    = 12


class Progress:
    """What the pass is doing, written to tag_progress.json so the app can show it.
    A timer thread does the writing: it doubles as a heartbeat, and keeps the numbers
    moving while the main thread is busy rebuilding the index."""

    def __init__(self, mode: str = "new"):
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._state = {"phase": "looking", "mode": mode, "total": 0, "done": 0, "flagged": 0,
                       "failed": 0, "recent": [], "started": time.time()}
        self._thread = threading.Thread(target=self._beat, daemon=True)

    def __enter__(self):
        self._write()
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self._stop.set()
        self._thread.join()
        self.set(phase="stopped" if exc_type else "done")
        self._write()

    def set(self, **values):
        with self._lock:
            self._state.update(values)

    def add(self, result):
        path_str, ok, present, score, toy = result
        with self._lock:
            s = self._state
            s["done"] += 1
            if not ok:
                s["failed"] += 1
                return
            s["flagged"] += present
            rel = os.path.relpath(path_str, paths.DOWNLOADS).replace("\\", "/")
            s["recent"].insert(0, {"rel": rel, "dick": present, "score": score, "dildo": toy})
            del s["recent"][RECENT_KEPT:]

    def _beat(self):
        while not self._stop.wait(PROGRESS_EVERY):
            self._write()

    def _write(self):
        with self._lock:
            state = dict(self._state, updated=time.time(), recent=list(self._state["recent"]))
        try:
            paths.save_json(paths.TAG_PROGRESS, state)
        except OSError:                 # the app is reading it: the next beat will do
            pass


def _needs_tag(path) -> bool:
    side = str(path) + ".tags.json"
    return not os.path.exists(side)


def _worker(path_str: str, frames: int, force: bool = False):
    # runs in a child process: its own ONNX sessions
    import tagger
    try:
        t = tagger.tag_file(path_str, frames=frames, force=force)
        d = t.get("dick", {})
        toy = bool((t.get("dildo") or {}).get("present"))
        return (path_str, True, bool(d.get("present")), float(d.get("score", 0)), toy)
    except Exception:
        return (path_str, False, False, 0.0, False)


def _feet_worker(path_str: str, frames: int):
    import tagger
    try:
        t = tagger.look_for_feet(path_str, frames=frames) or {}
        d, toy = t.get("dick") or {}, t.get("dildo") or {}
        return (path_str, True, bool(d.get("present")), float(d.get("score", 0)), bool(toy.get("present")))
    except Exception:
        return (path_str, False, False, 0.0, False)


def _needs_feet(path) -> bool:
    tag = paths.load_json(path.with_name(path.name + ".tags.json"), None)
    return bool(tag) and not tag.get("feet_checked")


def _current_checker() -> str:
    """What the tagger writes as "model" for the checker as it is now."""
    metrics = paths.load_json(paths.METRICS_FILE, {}) or {}
    if metrics.get("encoder") and metrics.get("trained_at"):
        return f"{metrics['encoder']}+logreg@{metrics['trained_at']}"
    return ""


def _worth_redoing(path, checker: str) -> bool:
    """An old answer a newer checker may change: something was found in the clip, or its
    length couldn't be read so only the start was looked at. Never one of the user's picks."""
    tag = paths.load_json(path.with_name(path.name + ".tags.json"), None)
    if not tag or tag.get("user_label") or (checker and tag.get("model") == checker):
        return False
    dick = tag.get("dick") or {}
    return bool(dick.get("source") == "model" or dick.get("present")
                or "MALE_GENITALIA_EXPOSED" in (tag.get("labels") or {})
                or not tag.get("duration"))


def _collect(folder, recheck: bool = False, feet: bool = False):
    checker = _current_checker() if recheck else ""
    wanted = (_needs_feet if feet else
              (lambda p: _worth_redoing(p, checker)) if recheck else _needs_tag)
    vids = []
    for p in paths.iter_media(folder):
        if paths.is_video(p) and wanted(p):
            vids.append(str(p))
    return vids


def run_once(folder, workers, frames, recheck=False, feet=False):
    with Progress("feet" if feet else "recheck" if recheck else "new") as progress:
        return _run(folder, workers, frames, progress, recheck, feet)


def _run(folder, workers, frames, progress, recheck, feet):
    vids = _collect(folder, recheck, feet)
    progress.set(phase="tagging", total=len(vids))
    if not vids:
        return 0
    what = ("videos to look at for feet" if feet else
            "old answers to check again" if recheck else "untagged videos")
    print(f"tagging {len(vids)} {what} with {workers} workers ...", flush=True)
    done = 0
    hits = 0
    t0 = time.time()
    fresh = []          # tagged but not in the index yet
    rebuilt = False
    with ProcessPoolExecutor(max_workers=workers) as ex:
        extra = (True,) if recheck else ()
        work = _feet_worker if feet else _worker
        futs = [ex.submit(work, v, frames, *extra) for v in vids]
        for fut in futs:
            fut.add_done_callback(lambda f: progress.add(f.result()))
        for fut in as_completed(futs):
            path_str, ok, present, _score, _toy = fut.result()
            done += 1
            if ok:
                fresh.append(path_str)
            if ok and present:
                hits += 1
            if done % 50 == 0:
                rate = done / max(1e-6, time.time() - t0)
                print(f"  {done}/{len(vids)} | dick-hits={hits} | {rate:.1f}/s", flush=True)
                import build_index
                try:
                    if rebuilt:
                        build_index.update(fresh)
                    else:
                        build_index.build()
                        rebuilt = True
                    fresh.clear()
                except OSError as e:      # the app has the index open: next batch
                    print("index not updated yet:", e, flush=True)
    progress.set(phase="finishing")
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
    ap.add_argument("--recheck", action="store_true")
    ap.add_argument("--feet", action="store_true")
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
        run_once(folder, args.workers, args.frames, recheck=args.recheck, feet=args.feet)


if __name__ == "__main__":
    main()
