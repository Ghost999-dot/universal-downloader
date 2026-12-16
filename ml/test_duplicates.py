"""The duplicate finder: what counts as the same clip, and what must not."""
import json
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import paths  # noqa: E402

np = pytest.importorskip("numpy")
pytest.importorskip("PIL")
import find_duplicates as dup  # noqa: E402

rng = np.random.default_rng(0)


def look():
    return rng.integers(0, 2, 256).astype(bool)


def nudged(a, bits):
    b = a.copy()
    b[:bits] = ~b[:bits]
    return b


def test_a_copy_matches_and_a_different_clip_does_not():
    a = [look() for _ in range(5)]
    assert dup.same_picture(a, [nudged(f, 8) for f in a])
    assert not dup.same_picture(a, [look() for _ in range(5)])


def test_one_very_different_moment_is_enough_to_keep_them_apart():
    a = [look() for _ in range(5)]
    assert not dup.same_picture(a, a[:4] + [look()])


def test_black_frames_prove_nothing():
    a = [look(), look(), None, None, None]
    assert not dup.same_picture(a, list(a))


def test_only_clips_of_the_same_length_with_alike_thumbnails_are_compared():
    t = look()
    items = [("a", 30.0, t), ("b", 30.3, nudged(t, 6)), ("c", 45.0, t), ("d", 30.1, look())]
    assert dup.candidate_pairs(items) == [("a", "b")]


def test_a_group_does_not_chain_through_a_middle_clip():
    matches = {("big", "mid"), ("mid", "small")}
    assert dup.group(["big", "mid", "small"], matches) == [["big", "mid"]]


# ── on real video files ──
def _make(path, source="testsrc", size="640x360", extra=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(paths.FFMPEG), "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"{source}=size={size}:rate=25:duration=12", *extra,
                    "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True)


@pytest.mark.skipif(not paths.FFMPEG.exists(), reason="needs the bundled ffmpeg")
def test_a_scan_finds_copies_and_leaves_different_clips_alone(tmp_path, monkeypatch):
    videos = tmp_path / "videos"
    for name, value in (("DOWNLOADS", videos), ("TAGS_INDEX", tmp_path / "tags_index.json")):
        monkeypatch.setattr(paths, name, value)
    monkeypatch.setattr(dup, "THUMBS", tmp_path / "thumbs")
    monkeypatch.setattr(dup, "RESULTS", tmp_path / "duplicates.json")
    monkeypatch.setattr(dup, "CACHE", tmp_path / "fingerprints.json")
    monkeypatch.setattr(dup, "PROGRESS", tmp_path / "dup_progress.json")

    original = videos / "maker" / "original.mp4"
    _make(original)
    (videos / "maker" / "exact copy.mp4").write_bytes(original.read_bytes())
    subprocess.run([str(paths.FFMPEG), "-v", "error", "-y", "-i", str(original), "-vf",
                    "scale=320:180", "-crf", "34", str(videos / "maker" / "smaller.mp4")],
                   check=True, capture_output=True)
    _make(videos / "maker" / "something else.mp4", source="testsrc2")
    dup.scan(workers=2)

    found = json.loads((tmp_path / "duplicates.json").read_text(encoding="utf-8"))
    groups = [sorted(pathlib.PurePosixPath(r).name for r in g["videos"]) for g in found["groups"]]
    assert groups == [["exact copy.mp4", "original.mp4", "smaller.mp4"]]
    assert sorted(pathlib.PurePosixPath(r).name for r in found["groups"][0]["identical"]) == [
        "exact copy.mp4", "original.mp4"]
    original_stat = original.stat()
    assert found["stamps"]["maker/original.mp4"] == [original_stat.st_size, int(original_stat.st_mtime)]
    state = json.loads((tmp_path / "dup_progress.json").read_text(encoding="utf-8"))
    assert state["phase"] == "done"

def test_every_pair_in_a_group_must_match():
    matches = {("a", "b"), ("a", "c")}                     # b and c are not alike
    assert dup.group(["a", "b", "c"], matches) == [["a", "b"]]
