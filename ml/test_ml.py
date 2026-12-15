"""Tests for the tagging pipeline's bookkeeping. No ML libraries needed: the video
decoding and the model training are stubbed, everything else is real."""
import json
import pathlib
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_index  # noqa: E402
import paths  # noqa: E402
import tag_folder  # noqa: E402


# ── automatic retraining ──────────────────────────────────────────────────────
@pytest.fixture
def learner(tmp_path, monkeypatch):
    """learn.py pointed at a temp folder. Each labelled clip yields 6 crops."""
    monkeypatch.setitem(sys.modules, "detect", types.ModuleType("detect"))
    trainer = types.ModuleType("train")
    trainer.runs, trainer.broken = 0, False

    def main():
        if trainer.broken:
            raise RuntimeError("training failed")
        trainer.runs += 1

    trainer.main = main
    monkeypatch.setitem(sys.modules, "train", trainer)
    import learn

    monkeypatch.setattr(learn, "USER_LABELS", tmp_path / "user_labels.jsonl")
    monkeypatch.setattr(learn, "LEARN_STATE", tmp_path / "learn_state.json")
    monkeypatch.setattr(learn, "UNTRAINED", tmp_path / "untrained.json", raising=False)
    monkeypatch.setattr(paths, "LABELS_CSV", tmp_path / "labels.csv")
    monkeypatch.setattr(learn, "_extract_crops_for",
                        lambda rel, cls: [f"{learn._rel_prefix(rel)}__{i}.jpg" for i in range(6)])

    def pick(rel, label, force=False):
        with learn.USER_LABELS.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"rel": rel, "label": label}) + "\n")
        return learn.process(force_train=force)

    return types.SimpleNamespace(pick=pick, trainer=trainer)


def test_picks_made_one_at_a_time_add_up_to_a_retrain(learner):
    assert learner.pick("a.mp4", "real")["trained"] is False      # 6 new crops
    assert learner.pick("b.mp4", "dildo")["trained"] is True      # 12
    assert learner.trainer.runs == 1


def test_the_count_starts_again_after_a_retrain(learner):
    learner.pick("a.mp4", "real")
    learner.pick("b.mp4", "dildo")
    assert learner.pick("c.mp4", "real")["trained"] is False
    assert learner.pick("d.mp4", "real")["trained"] is True
    assert learner.trainer.runs == 2


def test_a_forced_retrain_also_restarts_the_count(learner):
    learner.pick("a.mp4", "real")
    learner.pick("b.mp4", "dildo", force=True)
    assert learner.pick("c.mp4", "real")["trained"] is False


def test_a_failed_retrain_is_tried_again_on_the_next_pick(learner):
    learner.trainer.broken = True
    learner.pick("a.mp4", "real")
    assert learner.pick("b.mp4", "dildo")["trained"] is False
    learner.trainer.broken = False
    assert learner.pick("c.mp4", "real")["trained"] is True


# ── the index ─────────────────────────────────────────────────────────────────
@pytest.fixture
def library(tmp_path, monkeypatch):
    videos = tmp_path / "videos"
    (videos / "maker").mkdir(parents=True)
    monkeypatch.setattr(paths, "DOWNLOADS", videos)
    monkeypatch.setattr(paths, "TAGS_INDEX", tmp_path / "tags_index.json")
    monkeypatch.setattr(paths, "TAG_PROGRESS", tmp_path / "tag_progress.json", raising=False)

    def clip(name, tagged=False):
        video = videos / "maker" / name
        video.write_bytes(b"x")
        if tagged:
            tag(video)
        return str(video)

    def tag(video):
        rel = "maker/" + pathlib.Path(video).name
        pathlib.Path(str(video) + ".tags.json").write_text(
            json.dumps({"rel": rel, "dick": {"present": False}}), encoding="utf-8")

    def index():
        return json.loads(paths.TAGS_INDEX.read_text(encoding="utf-8"))["items"]

    return types.SimpleNamespace(videos=videos, clip=clip, tag=tag, index=index)


def test_update_adds_new_clips_without_rereading_the_library(library):
    # "maker/old.mp4" has no tag file, so a full rescan would drop it
    paths.save_json(paths.TAGS_INDEX, {"items": {"maker/old.mp4": {"rel": "maker/old.mp4"}}})
    build_index.update([library.clip("new.mp4", tagged=True)])
    assert sorted(library.index()) == ["maker/new.mp4", "maker/old.mp4"]


def test_update_skips_a_clip_deleted_since_it_was_tagged(library):
    paths.save_json(paths.TAGS_INDEX, {"items": {}})
    build_index.update([library.clip("gone.mp4")])        # its tag file is no longer there
    assert library.index() == {}


def test_update_rebuilds_from_scratch_when_there_is_no_index(library):
    library.clip("earlier.mp4", tagged=True)
    build_index.update([library.clip("new.mp4", tagged=True)])
    assert sorted(library.index()) == ["maker/earlier.mp4", "maker/new.mp4"]


@pytest.fixture
def tagging_pass(library, monkeypatch):
    """Run a real pass over 170 clips, with threads and a stand-in for the model."""
    def fake_worker(path_str, frames):
        library.tag(path_str)
        time.sleep(0.01)
        return (path_str, True, False, 0.0, False)

    monkeypatch.setattr(tag_folder, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(tag_folder, "_worker", fake_worker)
    for i in range(170):
        library.clip(f"clip{i:03d}.mp4")
    calls = []
    real_build, real_update = build_index.build, getattr(build_index, "update", None)

    def build():
        calls.append("full")
        return real_build()

    def update(videos):
        calls.append("add")
        return real_update(videos)

    monkeypatch.setattr(build_index, "build", build)
    monkeypatch.setattr(build_index, "update", update, raising=False)
    return types.SimpleNamespace(calls=calls, run=lambda: tag_folder.run_once(library.videos, 2, 5))


def test_a_pass_only_rescans_the_library_at_the_start_and_end(library, tagging_pass):
    assert tagging_pass.run() == 170
    assert tagging_pass.calls == ["full", "add", "add", "full"]
    assert len(library.index()) == 170


def test_a_busy_index_file_does_not_stop_the_pass(library, tagging_pass, monkeypatch):
    added = []
    real_update = build_index.update

    def busy_once(videos):
        added.append(len(videos))
        if len(added) == 1:
            raise PermissionError("index is open in the app")
        return real_update(videos)

    monkeypatch.setattr(build_index, "update", busy_once)
    assert tagging_pass.run() == 170
    assert added == [50, 100]          # the refused clips go in with the next batch
    assert len(library.index()) == 170


# ── progress the app can show ─────────────────────────────────────────────────
def _progress():
    return json.loads(paths.TAG_PROGRESS.read_text(encoding="utf-8"))


def test_a_pass_reports_which_clips_it_tagged(library, tagging_pass):
    tagging_pass.run()
    p = _progress()
    assert (p["phase"], p["total"], p["done"], p["failed"]) == ("done", 170, 170, 0)
    assert len(p["recent"]) == 12
    assert all(r["rel"].startswith("maker/clip") for r in p["recent"])


def test_a_pass_with_nothing_new_says_so(library):
    library.clip("old.mp4", tagged=True)
    assert tag_folder.run_once(library.videos, 2, 5) == 0
    assert (_progress()["phase"], _progress()["total"]) == ("done", 0)


def test_progress_keeps_moving_while_the_index_is_rebuilt(library, tagging_pass, monkeypatch):
    seen = []
    counted_build = build_index.build

    def slow_build():
        if not seen:
            time.sleep(2.5)
            seen.append(_progress()["done"])
        return counted_build()

    monkeypatch.setattr(build_index, "build", slow_build)
    tagging_pass.run()
    assert seen[0] > 50          # the rebuild started at 50; tagging carried on
