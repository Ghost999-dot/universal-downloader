"""The gate before the Telegram push: a video goes out only once it is tagged and is not a
copy of anything in the library or anything already sent."""
import json
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import paths  # noqa: E402

pytest.importorskip("numpy")
pytest.importorskip("PIL")
import find_duplicates as dup  # noqa: E402
import push_gate as gate  # noqa: E402

pytestmark = pytest.mark.skipif(not paths.FFMPEG.exists(), reason="needs the bundled ffmpeg")


def _make(path, source="testsrc", size="640x360"):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(paths.FFMPEG), "-v", "error", "-y", "-f", "lavfi",
                    "-i", f"{source}=size={size}:rate=25:duration=12",
                    "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True)
    return path


def _smaller(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(paths.FFMPEG), "-v", "error", "-y", "-i", str(src), "-vf", "scale=320:180",
                    "-crf", "34", str(dst)], check=True, capture_output=True)
    return dst


@pytest.fixture
def lib(tmp_path, monkeypatch):
    videos = tmp_path / "videos"
    monkeypatch.setattr(paths, "DOWNLOADS", videos)
    monkeypatch.setattr(paths, "TAGS_INDEX", tmp_path / "tags_index.json")
    monkeypatch.setattr(dup, "THUMBS", tmp_path / "thumbs")
    monkeypatch.setattr(dup, "CACHE", tmp_path / "fingerprints.json")
    monkeypatch.setattr(gate, "PUSHED", tmp_path / "pushed.json")
    monkeypatch.setattr(gate, "_tag", lambda path: True)
    return videos


def verdicts(*files):
    return gate.check([str(f) for f in files])


def test_a_new_clip_that_is_tagged_and_unique_is_cleared(lib):
    new = _make(lib / "maker" / "new.mp4")
    _make(lib / "maker" / "other.mp4", source="testsrc2")
    assert verdicts(new)[str(new)]["verdict"] == "clear"


def test_an_exact_copy_of_a_library_video_is_held(lib):
    original = _make(lib / "maker" / "original.mp4")
    twin = lib / "new" / "twin.mp4"
    twin.parent.mkdir(parents=True)
    twin.write_bytes(original.read_bytes())
    got = verdicts(twin)[str(twin)]
    assert got["verdict"] == "duplicate" and "original.mp4" in got["of"]


def test_a_resaved_copy_of_a_library_video_is_held(lib):
    original = _make(lib / "maker" / "original.mp4")
    small = _smaller(original, lib / "new" / "small.mp4")
    assert verdicts(small)[str(small)]["verdict"] == "duplicate"


def test_a_copy_of_something_already_sent_is_held_even_though_it_is_gone(lib):
    original = _make(lib / "maker" / "original.mp4")
    assert verdicts(original)[str(original)]["verdict"] == "clear"
    original.unlink()                       # sent, then deleted from the PC
    again = _smaller(_make(lib / "x" / "src.mp4"), lib / "new" / "again.mp4")   # re-saved later
    (lib / "x" / "src.mp4").unlink()
    got = verdicts(again)[str(again)]
    assert got["verdict"] == "duplicate" and got["of"] == "already sent"


def test_two_copies_in_one_batch_send_only_one(lib):
    big = _make(lib / "new" / "big.mp4")
    small = _smaller(big, lib / "new" / "small.mp4")
    got = verdicts(big, small)
    assert sorted(v["verdict"] for v in got.values()) == ["clear", "duplicate"]
    assert got[str(big)]["verdict"] == "clear"       # the better copy goes


def test_a_clip_is_never_a_duplicate_of_itself_when_checked_again(lib):
    new = _make(lib / "maker" / "new.mp4")
    assert verdicts(new)[str(new)]["verdict"] == "clear"
    assert verdicts(new)[str(new)]["verdict"] == "clear"     # the upload failed; try again


def test_a_clip_that_could_not_be_tagged_is_not_cleared(lib, monkeypatch):
    monkeypatch.setattr(gate, "_tag", lambda path: False)
    new = _make(lib / "maker" / "new.mp4")
    assert verdicts(new)[str(new)]["verdict"] == "unchecked"


def test_a_library_entry_whose_file_has_gone_does_not_block_a_new_clip(lib, tmp_path):
    new = _make(lib / "maker" / "new.mp4")
    ghost = lib / "maker" / "ghost.mp4"
    st = new.stat()
    cache = {"maker/ghost.mp4": {"size": st.st_size, "mtime": int(st.st_mtime), "dur": 12.0,
                                 "thumb": dup._pack(dup._frame(new, 3.0))}}
    (tmp_path / "fingerprints.json").write_text(json.dumps(cache), encoding="utf-8")
    assert not ghost.exists()
    assert verdicts(new)[str(new)]["verdict"] == "clear"


def _tagged(video, present, score, source="model", mark=None):
    tag = {"dick": {"present": present, "score": score, "source": source}}
    if mark:
        tag["user_label"] = mark
    pathlib.Path(str(video) + ".tags.json").write_text(json.dumps(tag), encoding="utf-8")


@pytest.mark.parametrize("present,score,source,mark,expect", [
    (True, 0.8, "model", None, {"present": True, "sure": False, "mine": None}),
    (True, 1.0, "model", None, {"present": True, "sure": True, "mine": None}),
    (True, 0.9999, "model", None, {"present": True, "sure": True, "mine": None}),
    (True, 1.0, "user", "real", {"present": True, "sure": True, "mine": "real"}),
    (False, 1.0, "user", "none", {"present": False, "sure": False, "mine": "none"}),
    (False, 0.0, "nudenet", None, {"present": False, "sure": False, "mine": None}),
])
def test_the_verdict_says_what_the_tagger_found_and_how_sure_it_was(lib, present, score, source, mark, expect):
    new = _make(lib / "maker" / "new.mp4")
    _tagged(new, present, score, source, mark)
    assert verdicts(new)[str(new)]["dick"] == expect


def test_a_file_that_has_gone_is_reported_gone(lib):
    assert verdicts(lib / "nothing.mp4")[str(lib / "nothing.mp4")]["verdict"] == "gone"


def test_something_that_is_not_a_video_needs_no_duplicate_check(lib):
    pic = lib / "maker" / "pic.jpg"
    pic.parent.mkdir(parents=True)
    pic.write_bytes(b"x" * 10)
    assert verdicts(pic)[str(pic)]["verdict"] == "clear"
