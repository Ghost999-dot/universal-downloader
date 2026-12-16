"""Tests for the tagging pipeline's bookkeeping. No ML libraries needed: the video
decoding and the model training are stubbed, everything else is real."""
import json
import pathlib
import subprocess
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
    monkeypatch.setattr(learn, "LOCK_FILE", tmp_path / "learn.lock")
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


# ── the accuracy number ───────────────────────────────────────────────────────
@pytest.fixture
def labelled(tmp_path, monkeypatch):
    """40 labelled videos of 6 crops each, and a stand-in image model. Crops from one video
    look alike and the look says nothing about the label."""
    np = pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    rng = np.random.default_rng(0)
    looks, rows, embedded = {}, [], []
    crops = tmp_path / "crops"
    crops.mkdir()

    def add(video, label, n=6):
        looks.setdefault(video, rng.normal(size=64))
        for i in range(n):
            name = f"{video}__f{i:02d}_0.jpg"
            (crops / name).write_bytes(b"x")
            rows.append(f"{name},{label}")
        (tmp_path / "labels.csv").write_text("crop,label\n" + "\n".join(rows) + "\n", encoding="utf-8")

    for v in range(40):
        add(f"user_{v:02d}", ("dick", "dildo")[int(rng.integers(2))])

    def embed_paths(files, kind=None):
        embedded.extend(f.name for f in files)
        return np.array([looks[f.name.split("__")[0]] + rng.normal(scale=0.01, size=64) for f in files])

    embed = types.ModuleType("embed")
    embed.embed_paths, embed.current = embed_paths, lambda: "stand-in"
    monkeypatch.setitem(sys.modules, "embed", embed)
    monkeypatch.delitem(sys.modules, "train", raising=False)
    monkeypatch.setattr(paths, "LABELS_CSV", tmp_path / "labels.csv")
    monkeypatch.setattr(paths, "CROPS_DIR", crops)
    monkeypatch.setattr(paths, "DATASET_DIR", tmp_path)
    monkeypatch.setattr(paths, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(paths, "MODEL_FILE", tmp_path / "model.joblib")
    monkeypatch.setattr(paths, "METRICS_FILE", tmp_path / "metrics.json")
    import train

    yield types.SimpleNamespace(train=train.main, add=add, embedded=embedded,
                                metrics=lambda: json.loads(paths.METRICS_FILE.read_text(encoding="utf-8")))
    sys.modules.pop("train", None)


def test_accuracy_is_measured_on_videos_the_model_never_saw(labelled):
    """An honest score here is near a coin toss; testing on crops of videos it trained on
    scores 100%."""
    labelled.train()
    assert labelled.metrics()["cv_accuracy"] < 0.75
    assert (labelled.metrics()["n"], labelled.metrics()["videos"]) == (240, 40)


def test_a_retrain_only_looks_at_new_crops(labelled):
    labelled.train()
    labelled.embedded.clear()
    labelled.add("user_new", "dick", n=2)
    labelled.train()
    assert sorted(labelled.embedded) == ["user_new__f00_0.jpg", "user_new__f01_0.jpg"]
    assert labelled.metrics()["n"] == 242


def test_the_saved_model_says_which_image_model_it_needs(labelled):
    joblib = pytest.importorskip("joblib")
    labelled.train()
    assert joblib.load(paths.MODEL_FILE)["clip"] == "stand-in"


# ── which image model ─────────────────────────────────────────────────────────
def test_the_better_image_model_is_used_once_it_is_there(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    monkeypatch.delitem(sys.modules, "embed", raising=False)
    import embed

    monkeypatch.setattr(paths, "MODEL_DIR", tmp_path)
    assert embed.current() == embed.CLIP
    (tmp_path / "siglip").mkdir()
    (tmp_path / "siglip" / "vision_model.onnx").write_bytes(b"x")
    assert embed.current() == embed.SIGLIP
    sys.modules.pop("embed", None)


def test_tagging_uses_the_image_model_the_checker_was_trained_with(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    Image = pytest.importorskip("PIL.Image")
    asked = []
    detect = types.ModuleType("detect")
    detect.MALE_EXPOSED = "male"
    detect.detect_image = lambda path: []
    detect.presence = lambda dets: {}
    detect.candidate_crops = lambda path, dets: [(Image.new("RGB", (32, 32)), {"class": "male"})]
    embed = types.ModuleType("embed")
    embed.embed_images = lambda crops, kind=None: asked.append(kind) or np.zeros((len(crops), 4))
    monkeypatch.setitem(sys.modules, "detect", detect)
    monkeypatch.setitem(sys.modules, "embed", embed)
    monkeypatch.delitem(sys.modules, "tagger", raising=False)
    import tagger

    head = types.SimpleNamespace(classes_=["dick", "dildo"],
                                 predict_proba=lambda X: np.array([[0.9, 0.1]]))
    monkeypatch.setattr(tagger, "_model", lambda: {"clf": head, "clip": "older-model", "trained_at": 1})
    picture = tmp_path / "shot.jpg"
    picture.write_bytes(b"x")
    assert tagger.tag_file(picture)["dick"]["present"] is True
    assert asked == ["older-model"]
    sys.modules.pop("tagger", None)


# ── reading videos ────────────────────────────────────────────────────────────
def test_a_clip_with_unusual_characters_still_reports_its_length(tmp_path, monkeypatch):
    """ffmpeg echoes the file name in UTF-8. Read with the Windows default it can't be
    decoded, the length came back as 0, and only the opening seconds got checked."""
    real_run = subprocess.run
    noisy = ("import sys; sys.stderr.buffer.write("
             "b'name \\x8f\\x9d.mp4\\n  Duration: 00:01:30.00, start')")
    monkeypatch.setattr(paths, "FFPROBE", tmp_path / "absent.exe")
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, **kw: real_run([sys.executable, "-c", noisy], **kw))
    assert paths.video_duration(tmp_path / "clip.mp4") == 90.0


# ── a second opinion (EraX) when the first detector sees nothing ──────────────
@pytest.fixture
def detector(monkeypatch):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    monkeypatch.delitem(sys.modules, "detect", raising=False)
    import detect
    yield detect
    sys.modules.pop("detect", None)


def _frames(tmp_path, n):
    from PIL import Image
    files = []
    for i in range(n):
        files.append(tmp_path / f"f{i:02d}.jpg")
        Image.new("RGB", (1280, 720)).save(files[-1])
    return files


def test_a_find_is_mapped_back_onto_the_original_frame(detector, tmp_path, monkeypatch):
    import numpy as np
    out = np.zeros((1, 9, 3), np.float32)           # 4 box numbers + 5 classes, 3 anchors
    out[0, :4, 1] = (320, 320, 100, 50)             # in the 640x640 letterboxed picture
    out[0, 4 + 3, 1] = 0.9                          # class 3 is the one we want
    model = types.SimpleNamespace(get_inputs=lambda: [types.SimpleNamespace(name="images")],
                                  run=lambda outputs, feed: [out])
    monkeypatch.setattr(detector, "_erax", lambda careful: model)
    found = detector.erax_box(_frames(tmp_path, 1)[0])
    assert found["box"] == [540, 310, 200, 100]     # 1280x720 was halved and padded 140 top
    assert found["score"] == pytest.approx(0.9)


def test_one_frame_alone_is_not_enough(detector, tmp_path, monkeypatch):
    hit = {"class": detector.MALE_EXPOSED, "score": 0.5, "box": [100, 100, 300, 200]}
    frames = _frames(tmp_path, 3)
    monkeypatch.setattr(detector, "erax_box", lambda f, careful=False: hit if f == frames[1] else None)
    assert detector.second_opinion_crops(frames) == []
    monkeypatch.setattr(detector, "erax_box", lambda f, careful=False: hit if f != frames[0] else None)
    found = detector.second_opinion_crops(frames)
    assert [frame for _crop, _det, frame in found] == [1, 2]
    assert found[0][0].size == (408, 272)           # the box plus the usual padding


def test_the_slower_model_is_used_for_learning_when_it_is_there(detector, tmp_path, monkeypatch):
    fast, careful = tmp_path / "n.onnx", tmp_path / "m.onnx"
    monkeypatch.setattr(detector, "ERAX_FAST", fast)
    monkeypatch.setattr(detector, "ERAX_CAREFUL", careful)
    fast.write_bytes(b"x")
    assert detector.erax_file(careful=True) == fast         # only the small one there
    careful.write_bytes(b"x")
    assert detector.erax_file(careful=True) == careful
    assert detector.erax_file(careful=False) == fast


def _tagger(monkeypatch, tmp_path, first_finds, asked):
    from PIL import Image
    detect = types.ModuleType("detect")
    detect.MALE_EXPOSED = "male"
    detect.detect_image = lambda path: []
    detect.presence = lambda dets: {}
    detect.candidate_crops = lambda path, dets: (
        [(Image.new("RGB", (32, 32)), {"class": "male"})] if first_finds else [])
    detect.second_opinion_crops = lambda frames: asked.append(len(frames)) or [
        (Image.new("RGB", (32, 32)), {"class": "male"}, 0)]
    embed = types.ModuleType("embed")
    embed.embed_images = lambda crops, kind=None: [[0.0]] * len(crops)
    monkeypatch.setitem(sys.modules, "detect", detect)
    monkeypatch.setitem(sys.modules, "embed", embed)
    monkeypatch.delitem(sys.modules, "tagger", raising=False)
    import numpy as np
    import tagger
    head = types.SimpleNamespace(classes_=["dick", "dildo"],
                                 predict_proba=lambda X: np.array([[0.1, 0.9]]))
    monkeypatch.setattr(tagger, "_model", lambda: {"clf": head, "clip": "m", "trained_at": 1})
    monkeypatch.setattr(paths, "sample_frames", lambda video, n, out: _frames(tmp_path, n))
    monkeypatch.setattr(paths, "video_duration", lambda video: 60.0)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    return tagger.tag_file(video)


@pytest.mark.parametrize("first_finds", [True, False])
def test_the_second_opinion_is_only_asked_when_the_first_sees_nothing(tmp_path, monkeypatch, first_finds):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    asked = []
    tag = _tagger(monkeypatch, tmp_path, first_finds, asked)
    sys.modules.pop("tagger", None)
    assert asked == ([] if first_finds else [5])
    assert tag["dildo"]["present"] is True
    assert tag.get("finder") == (None if first_finds else "erax")


@pytest.mark.parametrize("cls,careful", [("dildo", True), ("dick", True), ("neither", False)])
def test_a_pick_the_first_detector_misses_still_teaches(tmp_path, monkeypatch, cls, careful):
    pytest.importorskip("PIL")
    from PIL import Image
    detect = types.ModuleType("detect")
    detect.MALE_EXPOSED = "male"
    detect.detect_image = lambda path: []
    detect.candidate_crops = lambda path, dets, min_score=0: []
    asked = []
    detect.second_opinion_crops = lambda frames, careful=False: asked.append(careful) or [
        (Image.new("RGB", (64, 64)), {"score": s}, i) for i, s in ((2, 0.4), (5, 0.7))]
    monkeypatch.setitem(sys.modules, "detect", detect)
    monkeypatch.delitem(sys.modules, "learn", raising=False)
    import learn
    monkeypatch.setattr(paths, "DOWNLOADS", tmp_path)
    monkeypatch.setattr(paths, "CROPS_DIR", tmp_path)
    monkeypatch.setattr(paths, "sample_frames", lambda video, n, out: [out / "f00.jpg"])
    (tmp_path / "clip.mp4").write_bytes(b"x")
    saved = learn._extract_crops_for("clip.mp4", cls)
    sys.modules.pop("learn", None)
    # toy and real picks get the slower, better model; 'none' picks are most of them and
    # rarely yield anything, so they use the quick one
    assert asked == [careful]
    assert sorted(n.split("__")[1] for n in saved) == ["f02_x1.jpg", "f05_x0.jpg"]
    assert all((tmp_path / n).exists() for n in saved)


def test_a_long_run_of_picks_is_saved_as_it_goes(learner, monkeypatch):
    import learn
    for i in range(30):
        with learn.USER_LABELS.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"rel": f"{i:02d}.mp4", "label": "real"}) + "\n")
    done = []

    def extract(rel, cls):
        if len(done) == 27:
            raise KeyboardInterrupt
        done.append(rel)
        return []

    monkeypatch.setattr(learn, "_extract_crops_for", extract)
    with pytest.raises(KeyboardInterrupt):
        learn.process()
    assert len(paths.load_json(learn.LEARN_STATE, {})) == 25


# ── checking old answers again ────────────────────────────────────────────────
def _old_tag(path, **values):
    tag = {"rel": "maker/" + pathlib.Path(path).name, "kind": "video", "duration": 40.0,
           "labels": {}, "dick": {"present": False, "source": "nudenet"}, "model": None}
    tag.update(values)
    pathlib.Path(str(path) + ".tags.json").write_text(json.dumps(tag), encoding="utf-8")


def test_a_recheck_picks_only_the_answers_worth_redoing(library, monkeypatch):
    embed = types.ModuleType("embed")
    embed.current = lambda: "newer"
    monkeypatch.setitem(sys.modules, "embed", embed)
    monkeypatch.setattr(paths, "METRICS_FILE", library.videos.parent / "metrics.json")
    paths.METRICS_FILE.write_text(json.dumps({"encoder": "newer", "trained_at": 2}), encoding="utf-8")
    cases = {
        "judged-by-old-checker.mp4": {"model": "older+logreg@1", "dick": {"present": False, "source": "model"}},
        "guessed-before-any-checker.mp4": {"dick": {"present": True, "source": "nudenet"}},
        "something-was-seen.mp4": {"labels": {"MALE_GENITALIA_EXPOSED": 0.5}},
        "length-never-read.mp4": {"duration": 0},
        "nothing-there.mp4": {},
        "my-own-pick.mp4": {"user_label": "real", "dick": {"present": True, "source": "user"}},
        "already-new.mp4": {"model": "newer+logreg@2", "dick": {"present": True, "source": "model"}},
        "judged-before-the-last-retrain.mp4": {"model": "newer+logreg@1",
                                               "dick": {"present": False, "source": "model"}},
    }
    for name, values in cases.items():
        _old_tag(library.clip(name), **values)
    library.clip("never-tagged.mp4")
    picked = sorted(pathlib.Path(p).name for p in tag_folder._collect(library.videos, recheck=True))
    assert picked == ["guessed-before-any-checker.mp4", "judged-before-the-last-retrain.mp4",
                      "judged-by-old-checker.mp4", "length-never-read.mp4", "something-was-seen.mp4"]


def test_a_recheck_replaces_the_old_answer(library, monkeypatch):
    embed = types.ModuleType("embed")
    embed.current = lambda: "newer"
    monkeypatch.setitem(sys.modules, "embed", embed)
    video = library.clip("a.mp4")
    _old_tag(video, dick={"present": True, "source": "nudenet"})
    forced = []
    monkeypatch.setattr(tag_folder, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(tag_folder, "_worker",
                        lambda path, frames, force=False: forced.append(force) or (path, True, False, 0.0, False))
    assert tag_folder.run_once(library.videos, 1, 5, recheck=True) == 1
    assert forced == [True]
    assert _progress()["mode"] == "recheck"


def test_tagging_again_never_overwrites_your_own_pick(tmp_path, monkeypatch):
    detect = types.ModuleType("detect")
    detect.MALE_EXPOSED = "male"
    detect.detect_image = lambda path: []
    detect.presence = lambda dets: {}
    detect.candidate_crops = lambda path, dets: []
    monkeypatch.setitem(sys.modules, "detect", detect)
    monkeypatch.delitem(sys.modules, "tagger", raising=False)
    import tagger

    monkeypatch.setattr(tagger, "_model", lambda: None)
    picture = tmp_path / "shot.jpg"
    picture.write_bytes(b"x")
    side = tagger.sidecar_for(picture)
    mine = {"user_label": "dildo", "dildo": {"present": True, "source": "user"}}
    side.write_text(json.dumps(mine), encoding="utf-8")
    assert tagger.tag_file(picture, force=True) == mine
    assert json.loads(side.read_text(encoding="utf-8")) == mine
    sys.modules.pop("tagger", None)


def test_a_clip_deleted_before_its_turn_gets_no_tag_file(tmp_path, monkeypatch):
    detect = types.ModuleType("detect")
    detect.MALE_EXPOSED = "male"
    monkeypatch.setitem(sys.modules, "detect", detect)
    monkeypatch.delitem(sys.modules, "tagger", raising=False)
    import tagger

    monkeypatch.setattr(tagger, "_model", lambda: None)
    gone = tmp_path / "gone.mp4"
    with pytest.raises(FileNotFoundError):
        tagger.tag_file(gone)
    assert not tagger.sidecar_for(gone).exists()
    sys.modules.pop("tagger", None)


# ── feet ──────────────────────────────────────────────────────────────────────
def test_bare_feet_are_recorded(detector):
    seen = detector.presence([{"class": "FEET_EXPOSED", "score": 0.6},
                              {"class": "FEET_COVERED", "score": 0.9}])
    assert seen == {"FEET_EXPOSED": 0.6}


def test_looking_for_feet_changes_nothing_else(tmp_path, monkeypatch):
    detect = types.ModuleType("detect")
    detect.MALE_EXPOSED = "male"
    looked = []
    detect.detect_image = lambda path: looked.append(path) or []
    detect.presence = lambda dets: {"FEET_EXPOSED": 0.8}
    monkeypatch.setitem(sys.modules, "detect", detect)
    monkeypatch.delitem(sys.modules, "tagger", raising=False)
    import tagger

    monkeypatch.setattr(paths, "sample_frames", lambda video, n, out: ["f0", "f1"])
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x")
    side = tagger.sidecar_for(video)
    mine = {"user_label": "dildo", "dick": {"present": False}, "dildo": {"present": True}, "labels": {}}
    side.write_text(json.dumps(mine), encoding="utf-8")
    tagger.look_for_feet(video)
    after = json.loads(side.read_text(encoding="utf-8"))
    assert after == {**mine, "labels": {"FEET_EXPOSED": 0.8}, "feet_checked": True}
    looked.clear()
    tagger.look_for_feet(video)                      # once is enough
    assert looked == []
    sys.modules.pop("tagger", None)


def test_the_feet_pass_takes_only_tagged_videos_not_yet_looked_at(library, monkeypatch):
    _old_tag(library.clip("old.mp4"))
    _old_tag(library.clip("done.mp4"), feet_checked=True)
    library.clip("never-tagged.mp4")                 # ordinary tagging will look at its feet
    assert [pathlib.Path(p).name for p in tag_folder._collect(library.videos, feet=True)] == ["old.mp4"]
    called = []
    monkeypatch.setattr(tag_folder, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(tag_folder, "_feet_worker",
                        lambda path, frames: called.append(path) or (path, True, False, 0.0, False))
    assert tag_folder.run_once(library.videos, 1, 5, feet=True) == 1
    assert _progress()["mode"] == "feet" and len(called) == 1
