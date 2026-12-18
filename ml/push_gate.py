"""The last gate before the Telegram push. A finished video goes out only once

  1. it has been tagged, and
  2. it is not a copy of anything in the library, or of anything already sent.

  python push_gate.py --in files.json --out verdicts.json

`files.json` is a list of absolute paths. `verdicts.json` says, for each one,
  {"verdict": "clear" | "duplicate" | "unchecked" | "gone", "of": what it copies}.
Only "clear" files are sent. Nothing is deleted here.

A cleared video's fingerprint is kept in pushed_fingerprints.json, because the upload then
deletes it from the PC and later copies of it must still be recognised.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import pathlib
from concurrent.futures import ThreadPoolExecutor

import paths
import find_duplicates as fd

PUSHED = paths.ML_DIR / "pushed_fingerprints.json"      # {path: fingerprint} of everything cleared
# The scan lets thumbnails differ by up to fd.THUMB_LOOSE bits to catch everything; re-saved copies
# measured 9-37 bits apart. A gate runs on every download, so it looks at fewer, closer candidates.
GATE_THUMB = 45
SURE = 0.9999                                           # a dick call this certain needs no check


def _tag(path: pathlib.Path) -> bool:
    """Tag the file if it isn't yet (its tag file holds the checker's answer)."""
    try:
        import tagger
        tagger.tag_file(path)
        return True
    except Exception:
        return False


def _index(videos) -> None:
    """Add newly tagged videos to the tag index in one write: rewriting the whole index for
    every video made a batch take far longer than the checking itself."""
    try:
        import build_index
        build_index.update([pathlib.Path(v) for v in videos])
    except Exception:
        pass


def _digest(path: pathlib.Path) -> bytes:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def _fingerprint(path: pathlib.Path):
    """What identifies a video: size, three sampled chunks, length, thumbnail and five moments.
    None if its length or picture can't be read."""
    size = path.stat().st_size
    seconds = paths.video_duration(path)
    if seconds <= 0:
        return None
    frames = [fd._frame(path, seconds * at) for at in fd.MOMENTS]
    if sum(f is not None for f in frames) < fd.MIN_MOMENTS:
        return None
    return {"size": size, "quick": fd._quick(path, size).hex(), "dur": seconds,
            "thumb": fd._pack(fd._frame(path, float(fd.THUMB_AT))),
            "frames": [fd._pack(f) for f in frames]}


def _safe_print(path: pathlib.Path):
    """A video's fingerprint, or None for something that isn't one or can't be read."""
    if not paths.is_video(path):
        return None
    try:
        return _fingerprint(path)
    except OSError:
        return None


def _alike_in_picture(mine, ref) -> bool:
    if abs(mine["dur"] - ref["dur"]) > fd.LENGTH_SLACK:
        return False
    a, b = fd._unpack(mine["thumb"]), fd._unpack(ref["thumb"])
    if a is not None and b is not None and int((a != b).sum()) > GATE_THUMB:
        return False
    frames = ref.get("frames")
    if frames is None:
        middle = len(fd.MOMENTS) // 2
        if "_mid" not in ref:
            ref["_mid"] = _moment(ref, middle)      # kept: the next video meets this one too
        first = ref["_mid"]
        mine_middle = fd._unpack(mine["frames"][middle])
        if first is not None and mine_middle is not None \
                and int((first != mine_middle).sum()) > fd.MATCH_WORST:
            return False                # no match is possible: skip the other four
        frames = ref["frames"] = _frames_of(ref, middle, fd._pack(first))
    return fd.same_picture([fd._unpack(x) for x in mine["frames"]],
                           [fd._unpack(x) for x in frames or []])


def _moment(ref, index):
    path = ref.get("path")
    return fd._frame(path, ref["dur"] * fd.MOMENTS[index]) if path else None


def _frames_of(ref, done=None, packed=None):
    path = ref.get("path")
    if not path:
        return None
    return [packed if i == done else fd._pack(fd._frame(path, ref["dur"] * at))
            for i, at in enumerate(fd.MOMENTS)]


def _refresh_cache(workers: int = 3) -> dict:
    """Fingerprint the library videos the duplicate finder has not seen yet (new downloads),
    so a new clip is also compared against those."""
    cache = paths.load_json(fd.CACHE, {}) or {}
    todo = []
    for p in paths.iter_media(paths.DOWNLOADS):
        if not paths.is_video(p):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        rel, stamp = p.relative_to(paths.DOWNLOADS).as_posix(), (st.st_size, int(st.st_mtime))
        have = cache.get(rel) or {}
        if (have.get("size"), have.get("mtime")) != stamp or "thumb" not in have:
            todo.append((rel, p, stamp))

    def basics(item):
        rel, p, stamp = item
        return {"size": stamp[0], "mtime": stamp[1], "dur": paths.video_duration(p),
                "thumb": fd._pack(fd._thumb_hash(rel, stamp[1]))}

    if todo:
        with ThreadPoolExecutor(workers) as ex:
            for (rel, _p, _s), value in zip(todo, ex.map(basics, todo)):
                cache[rel] = value
        try:
            paths.save_json(fd.CACHE, cache)
        except OSError:
            pass
    return cache


def _references(skip: set, cache) -> list:
    """Everything a new video could be a copy of: the library and everything already sent."""
    refs = []
    for rel, v in cache.items():
        path = paths.DOWNLOADS / rel
        if path not in skip and v.get("dur", 0) > 0:
            refs.append({"label": rel, "path": path, "size": v.get("size"), "dur": v["dur"],
                         "thumb": v.get("thumb"), "frames": v.get("frames"), "library": True})
    for key, v in (paths.load_json(PUSHED, {}) or {}).items():
        if pathlib.Path(key) not in skip:
            refs.append(dict(v, label="already sent", path=None, library=False))
    return refs


def _still_there(ref) -> bool:
    """A library entry counts only while its file is there, unchanged."""
    try:
        return ref["path"].stat().st_size == ref["size"]
    except OSError:
        return False


def _copy_of(mine, path, refs):
    """The label of what `mine` copies, or None."""
    sha = None
    for ref in refs:
        if ref["size"] == mine["size"] and (ref["library"] and _still_there(ref) or not ref["library"]):
            if ref["library"]:
                sha = sha or _digest(path)
                if _digest(ref["path"]) == sha:
                    return ref["label"]
            elif ref.get("quick") == mine["quick"]:
                return ref["label"]
    near = [r for r in refs if not r["library"] or abs(r["dur"] - mine["dur"]) <= fd.LENGTH_SLACK]
    with ThreadPoolExecutor(3) as ex:                   # the middle moments are read in parallel
        list(ex.map(lambda r: _prefetch(mine, r), near))
    for ref in near:
        if _alike_in_picture(mine, ref) and (not ref["library"] or _still_there(ref)):
            return ref["label"]
    return None


def _prefetch(mine, ref) -> None:
    """Read the middle moment of a close candidate so the comparison can rule it out."""
    if ref.get("frames") is None and "_mid" not in ref and _thumb_close(mine, ref):
        ref["_mid"] = _moment(ref, len(fd.MOMENTS) // 2)


def _thumb_close(mine, ref) -> bool:
    a, b = fd._unpack(mine["thumb"]), fd._unpack(ref["thumb"])
    return abs(mine["dur"] - ref["dur"]) <= fd.LENGTH_SLACK and (
        a is None or b is None or int((a != b).sum()) <= GATE_THUMB)


def _found(path: pathlib.Path) -> dict:
    """What the tagger found in this clip and how sure it is. Only a dick call from the
    trained checker at full certainty, or one the user made, counts as sure."""
    tag = paths.load_json(pathlib.Path(str(path) + ".tags.json"), {}) or {}
    dick = tag.get("dick") or {}
    present, mine = bool(dick.get("present")), tag.get("user_label")
    sure = present and (mine == "real" or (dick.get("source") in ("model", "user")
                                           and float(dick.get("score") or 0) >= SURE))
    return {"present": present, "sure": bool(sure), "mine": mine}


def check(files) -> dict:
    """{path: verdict} for each file, best copy first so that of several copies it is the
    biggest that goes."""
    out, found = {}, []
    for f in files:
        p = pathlib.Path(f)
        if not p.is_file():
            out[str(f)] = {"verdict": "gone"}
        else:
            found.append(p)
    found.sort(key=lambda p: -p.stat().st_size)
    pushed = paths.load_json(PUSHED, {}) or {}
    cache = _refresh_cache() if found else {}
    here = set(found)                           # judged against each other below, not the library
    batch = []                                  # cleared in this very check
    base = _references(here, cache)             # the library and what was sent, built once
    fresh = []                                  # tagged just now: for the index
    with ThreadPoolExecutor(3) as ex:           # reading five moments of each video is the slow part
        prints = dict(zip(found, ex.map(_safe_print, found)))
    for p in found:
        key = str(p)
        had = pathlib.Path(key + ".tags.json").exists()
        if _tag(p):
            if not had:
                fresh.append(p)
        else:
            out[key] = {"verdict": "unchecked", "reason": "could not be tagged"}
            continue
        tagged = _found(p)
        if not paths.is_video(p):
            out[key] = {"verdict": "clear", "dick": tagged}     # a picture or sound: nothing to compare
            continue
        mine = prints.get(p)
        if mine is None:
            out[key] = {"verdict": "unchecked", "reason": "could not read the video"}
            continue
        refs = base + batch
        of = _copy_of(mine, p, refs)
        if of:
            out[key] = {"verdict": "duplicate", "of": of, "dick": tagged}
            continue
        out[key] = {"verdict": "clear", "dick": tagged}
        pushed[key] = mine
        batch.append(dict(mine, label=p.name, path=None, library=False, frames=mine["frames"]))
    if fresh:
        _index(fresh)
    try:
        paths.save_json(PUSHED, pushed)
    except OSError:
        pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="source", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    files = json.loads(pathlib.Path(args.source).read_text(encoding="utf-8"))
    paths.save_json(pathlib.Path(args.out), check(files))


if __name__ == "__main__":
    main()
