"""Find videos that are the same clip: identical files, and copies re-saved at another size or
quality. Writes ml/duplicates.json for the app and deletes nothing.

  python find_duplicates.py              # scan downloads/videos

Three passes, each cheaper than the next is exact: clips are only compared if their lengths
match and their thumbnails look alike, and only then are five moments of each compared.
Fingerprints are cached, so a later scan only reads what is new.
"""
from __future__ import annotations
import argparse
import hashlib
import io
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image

import paths

THUMBS   = paths.ML_DIR / "thumbs"                  # the app's thumbnails
RESULTS  = paths.ML_DIR / "duplicates.json"
CACHE    = paths.ML_DIR / "fingerprints.json"
PROGRESS = paths.ML_DIR / "dup_progress.json"

# Measured on this library: re-compressed copies differ by 9-28 of 256 bits on average (worst
# moment up to 37), different clips of the same length by 109 or more.
MATCH_MEAN    = 40
MATCH_WORST   = 60
MIN_MOMENTS   = 3           # black or blank frames don't count; this many real ones must
THUMB_LOOSE   = 60          # first pass only: worth a proper look
LENGTH_SLACK  = 0.5         # seconds
FLAT          = 8           # grey-level spread below which a frame shows nothing
MOMENTS       = (0.1, 0.3, 0.5, 0.7, 0.9)
THUMB_AT      = "3"         # where the app takes its thumbnails
CHUNK         = 256 * 1024
SAVE_EVERY    = 200
_FLAGS        = (0x08000000 | 0x00004000) if os.name == "nt" else 0   # hidden, below normal


def _hash(gray: np.ndarray):
    """256-bit difference hash of a 16x17 grey picture, or None if there's nothing in it."""
    gray = gray.astype(int)
    if gray.std() < FLAT:
        return None
    return (gray[:, 1:] > gray[:, :-1]).ravel()


def _pack(bits):
    return None if bits is None else np.packbits(bits).tobytes().hex()


def _unpack(text):
    return None if not text else np.unpackbits(np.frombuffer(bytes.fromhex(text), np.uint8)).astype(bool)


def _frame(path, at: float):
    try:
        raw = subprocess.run(
            [str(paths.FFMPEG), "-nostdin", "-v", "error", "-threads", "1", "-ss", f"{at:.2f}",
             "-i", str(path), "-frames:v", "1", "-vf", "scale=17:16", "-pix_fmt", "gray",
             "-f", "rawvideo", "-"], capture_output=True, timeout=90, creationflags=_FLAGS).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if len(raw) != 17 * 16:
        return None
    return _hash(np.frombuffer(raw, np.uint8).reshape(16, 17))


def same_picture(a, b) -> bool:
    """Do two clips' five moments show the same thing?"""
    distances = [int((x != y).sum()) for x, y in zip(a, b) if x is not None and y is not None]
    return (len(distances) >= MIN_MOMENTS and max(distances) <= MATCH_WORST
            and sum(distances) / len(distances) <= MATCH_MEAN)


def candidate_pairs(items) -> list:
    """[(rel, rel)] worth a proper look, from [(rel, seconds, thumbnail hash or None)]."""
    items = sorted((i for i in items if i[1] > 0 and i[2] is not None), key=lambda i: i[1])
    if not items:
        return []
    lengths = np.array([i[1] for i in items])
    bits = np.packbits(np.array([i[2] for i in items]), axis=1)
    count = np.array([bin(n).count("1") for n in range(256)], np.uint16)
    pairs = []
    for i in range(len(items) - 1):
        end = int(np.searchsorted(lengths, lengths[i] + LENGTH_SLACK, side="right"))
        if end <= i + 1:
            continue
        far = count[bits[i + 1:end] ^ bits[i]].sum(axis=1)
        for j in np.nonzero(far <= THUMB_LOOSE)[0]:
            pairs.append(tuple(sorted((items[i][0], items[i + 1 + int(j)][0]))))
    return pairs


def group(ordered, matches) -> list:
    """Groups of 2+ in which every member matches every other, because any of them may
    be the one that is kept."""
    near = {}
    for a, b in matches:
        near.setdefault(a, set()).add(b)
        near.setdefault(b, set()).add(a)
    taken, groups = set(), []
    for rel in ordered:
        if rel in taken or rel not in near:
            continue
        members = [rel]
        for r in ordered:
            if r in near[rel] and r not in taken and all(r in near[m] for m in members):
                members.append(r)
        if len(members) > 1:
            taken.update(members)
            groups.append(members)
    return groups


def _quick(path, size: int) -> bytes:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for at in (0, max(0, size // 2 - CHUNK // 2), max(0, size - CHUNK)):
            f.seek(at)
            h.update(f.read(CHUNK))
    return h.digest()


def _identical(files) -> list:
    """Sets of byte-identical files: same size, same samples, then the whole file."""
    def split(sets, key):
        out = []
        for members in sets:
            by = {}
            for rel in members:
                try:
                    by.setdefault(key(rel), []).append(rel)
                except OSError:
                    pass
            out += [g for g in by.values() if len(g) > 1]
        return out

    def whole(rel):
        with open(paths.DOWNLOADS / rel, "rb") as f:
            return hashlib.file_digest(f, "sha256").digest()

    sets = split([list(files)], lambda r: files[r][0])
    sets = split(sets, lambda r: _quick(paths.DOWNLOADS / r, files[r][0]))
    return split(sets, whole)


def _thumb_hash(rel: str, mtime: int):
    """From the app's thumbnail when there is one, else the same frame taken now."""
    key = hashlib.md5(f"{rel}:{mtime}".encode("utf-8", "ignore")).hexdigest()
    try:
        with Image.open(THUMBS / f"{key}.jpg") as im:
            return _hash(np.asarray(im.convert("L").resize((17, 16), Image.BILINEAR)))
    except OSError:
        return _frame(paths.DOWNLOADS / rel, float(THUMB_AT))


class _Report:
    def __init__(self):
        self.state = {"phase": "looking", "done": 0, "total": 0, "groups": 0,
                      "started": time.time()}
        self._written = 0.0

    def set(self, force=False, **values):
        self.state.update(values)
        if force or time.time() - self._written > 1:
            self._written = time.time()
            try:
                paths.save_json(PROGRESS, dict(self.state, updated=self._written))
            except OSError:             # the app is reading it: next time
                pass


def scan(workers: int = 4) -> int:
    report = _Report()
    report.set(force=True)
    files = {}                          # rel -> (size, mtime)
    for p in paths.iter_media(paths.DOWNLOADS):
        if paths.is_video(p):
            try:
                st = p.stat()
                files[p.relative_to(paths.DOWNLOADS).as_posix()] = (st.st_size, int(st.st_mtime))
            except OSError:
                pass

    cache = {r: v for r, v in (paths.load_json(CACHE, {}) or {}).items()
             if r in files and (v.get("size"), v.get("mtime")) == files[r]}
    index = (paths.load_json(paths.TAGS_INDEX, {}) or {}).get("items", {})

    def save_cache():
        try:
            paths.save_json(CACHE, cache)
        except OSError:
            pass

    def each(rels, work, phase):
        report.set(force=True, phase=phase, done=0, total=len(rels))
        with ThreadPoolExecutor(workers) as ex:
            for n, (rel, value) in enumerate(zip(rels, ex.map(work, rels)), 1):
                cache.setdefault(rel, {"size": files[rel][0], "mtime": files[rel][1]}).update(value)
                report.set(done=n)
                if n % SAVE_EVERY == 0:
                    save_cache()
        save_cache()

    def basics(rel):
        seconds = (index.get(rel) or {}).get("duration") or paths.video_duration(paths.DOWNLOADS / rel)
        return {"dur": seconds, "thumb": _pack(_thumb_hash(rel, files[rel][1]))}

    each([r for r in files if "thumb" not in cache.get(r, {})], basics, "comparing thumbnails")

    same = _identical(files)
    pairs = candidate_pairs([(r, cache[r]["dur"], _unpack(cache[r]["thumb"]))
                             for r in files if r in cache])
    matches = {tuple(sorted((a, b))) for s in same for a in s for b in s if a != b}

    def moments(rel):
        seconds = cache[rel]["dur"]
        return {"frames": [_pack(_frame(paths.DOWNLOADS / rel, seconds * at)) for at in MOMENTS]}

    def publish():
        ordered = sorted({r for pair in matches for r in pair}, key=lambda r: -files[r][0])
        groups = [{"videos": members,
                   "identical": next((s for s in same if len(set(s) & set(members)) > 1), [])}
                  for members in group(ordered, matches)]
        try:
            stamps = {r: list(files[r]) for g in groups for r in g["videos"]}
            paths.save_json(RESULTS, {"scanned": time.time(), "groups": groups, "stamps": stamps})
        except OSError:
            pass
        report.set(groups=len(groups))

    wanted = sorted({r for pair in pairs for r in pair})
    todo = [r for r in wanted if "frames" not in cache[r]]
    publish()                           # identical files show up straight away
    step = max(1, workers * 50)
    for start in range(0, len(todo) + 1, step):
        chunk = todo[start:start + step]
        if chunk:
            each(chunk, moments, "checking look-alikes")
            report.set(force=True, done=min(start + step, len(todo)), total=len(todo))
        for a, b in pairs:
            if (a, b) not in matches and "frames" in cache[a] and "frames" in cache[b]:
                if same_picture([_unpack(x) for x in cache[a]["frames"]],
                                [_unpack(x) for x in cache[b]["frames"]]):
                    matches.add((a, b))
        publish()
    report.set(force=True, phase="done")
    return report.state["groups"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    try:
        print(f"{scan(args.workers)} groups of duplicates")
    except BaseException:
        _Report().set(force=True, phase="stopped")
        raise


if __name__ == "__main__":
    main()
