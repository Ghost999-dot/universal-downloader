"""Regression tests for the pure logic in server.py — the filtering, parsing, and
job-trimming that reliability depends on.

Run:
    cd "D:\\Coding thingy2\\UNI\\source"
    python -m pytest test_server.py -v

Import strategy: server.py runs setup at import time (creates downloads/ + _work/ next
to itself, loads JSON caches). To avoid polluting source/, we copy server.py into a
temp dir and import the COPY there, so all side-effect files land in the temp dir.
Tests are deterministic — no network, no real downloads, no time/random dependence.
"""
import importlib.util, json, os, shutil, sys, tempfile, types
import pytest

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")


@pytest.fixture(scope="module")
def srv():
    tmp = tempfile.mkdtemp(prefix="udtest_")
    dst = os.path.join(tmp, "server.py")
    shutil.copy2(SRC, dst)
    spec = importlib.util.spec_from_file_location("udserver_test", dst)
    m = importlib.util.module_from_spec(spec)
    sys.modules["udserver_test"] = m
    spec.loader.exec_module(m)            # module-level setup runs inside tmp
    m._persist_enabled = False           # never write state during tests
    yield m
    shutil.rmtree(tmp, ignore_errors=True)


# ── content filter: keyword + whole-word (the TS/"tits" false-positive boundary) ──
@pytest.mark.parametrize("title,blocked", [
    ("TS compilation", True),
    ("trans girl", True),
    ("shemale", True),
    ("hot ts4", True),            # whole-word + trailing digit
    ("femboy fun", True),
    ("nice tits", False),         # 'ts' inside 'tits' must NOT match
    ("cute cats", False),
    ("low costs", False),
    ("beach vacation", False),
    ("", False),
])
def test_is_blocked_title(srv, title, blocked):
    assert srv._is_blocked_title(title) is blocked


# ── dead-vs-transient error classification ──
@pytest.mark.parametrize("msg,dead", [
    ("HTTP Error 404: Not Found", True),
    ("This private video is unavailable", True),
    ("account has been suspended", True),
    ("Unsupported URL: https://...", False),   # transient on erome live albums
    ("Connection timed out", False),
    ("", False),
])
def test_is_dead_error(srv, msg, dead):
    assert srv._is_dead_error(msg) is dead


# ── url / name helpers ──
def test_album_id_from_url(srv):
    assert srv._album_id_from_url("https://www.erome.com/a/AbC123") == "AbC123"
    assert srv._album_id_from_url("not-a-url") is None

def test_is_profile(srv):
    assert srv._is_profile("https://www.erome.com/someuser") is True
    assert srv._is_profile("https://www.erome.com/a/AbC123") is False

def test_safe_name(srv):
    assert srv._safe_name('a/b:c*?"<>|d') == "abcd"
    assert srv._safe_name("...name...") == "name"
    assert len(srv._safe_name("x" * 200)) <= 80


# ── deep tag scan scoping: og:title + album-tags are read ──
def test_album_texts_reads_own_title_and_tags(srv):
    html = ('<meta property="og:title" content="Sunny Beach Set">'
            '<a class="album-tag" href="/search?q=bikini">bikini</a>')
    txt = srv._album_texts(html)
    assert "Sunny Beach Set" in txt
    assert "bikini" in txt


# ── job trimming: cap finished/error, never drop active/queued ──
def test_trim_jobs_caps_finished_keeps_queued(srv):
    srv._jobs.clear()
    srv.MAX_JOBS_KEEP = 50
    for i in range(60):
        j = srv.Job(f"f{i:03d}", f"http://x/{i}", "mp4", "best", False)
        j.status = "finished"
        srv._jobs[j.id] = j
    q = srv.Job("Q1", "http://q/1", "mp4", "best", False); q.status = "queued"
    srv._jobs["Q1"] = q
    removed = srv._trim_jobs()
    finished = [j for j in srv._jobs.values() if j.status == "finished"]
    queued   = [j for j in srv._jobs.values() if j.status == "queued"]
    assert removed == 10
    assert len(finished) == 50
    assert len(queued) == 1
    assert "f000" not in srv._jobs        # oldest dropped first
    assert "f059" in srv._jobs            # newest retained
    srv._jobs.clear()


# ── hardening wiring guards (cheap structural checks) ──
def test_http_get_has_retry(srv):
    import inspect
    assert "tries" in inspect.signature(srv._http_get).parameters

def test_csrf_protected_set(srv):
    assert "/api/shutdown" in srv._CSRF_PROTECTED
    assert "/api/pause" in srv._CSRF_PROTECTED
    assert "/api/download" not in srv._CSRF_PROTECTED   # must stay open for the userscript


# ── CSRF guard: cross-site pages can't drive job control or open folders ──
EVIL = {"Origin": "https://evil.example"}

@pytest.mark.parametrize("path", [
    "/api/jobs/cancel_all",
    "/api/jobs/retry_failed",
    "/api/jobs/abc123/retry",
    "/api/folder",
])
def test_csrf_blocks_cross_origin(srv, path):
    r = srv.app.test_client().post(path, json={}, headers=EVIL)
    assert r.status_code == 403

def test_csrf_protected_routes_listed(srv):
    for p in ("/api/jobs/cancel_all", "/api/jobs/retry_failed", "/api/folder"):
        assert p in srv._CSRF_PROTECTED
    assert srv._is_csrf_protected("/api/jobs/abc123/retry", "POST")
    assert srv._is_csrf_protected("/api/jobs/abc123", "DELETE")
    assert not srv._is_csrf_protected("/api/download", "POST")   # userscript bubble stays open

def test_csrf_allows_same_origin_folder(srv, monkeypatch):
    calls = []
    monkeypatch.setattr(srv.subprocess, "Popen", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(srv.sys, "platform", "linux")
    origin = {"Origin": f"http://127.0.0.1:{srv.PORT}"}
    r = srv.app.test_client().post("/api/folder", json={}, headers=origin)
    assert r.status_code == 200 and len(calls) == 1


# ── /api/folder: profile must be a single folder name (no traversal) ──
@pytest.mark.parametrize("prof,ok", [
    ("", True),
    ("someuser", True),
    ("some_user-2", True),
    ("..", False),
    ("../..", False),
    ("..\\..\\Windows", False),
    ("a/b", False),
    ("a\\b", False),
    ("C:", False),
    ("foo..bar", False),
    (None, False),
    (123, False),
])
def test_safe_profile_name(srv, prof, ok):
    assert srv._safe_profile_name(prof) is ok

@pytest.mark.parametrize("prof", ["..", "../../etc", "..\\..", "a/b"])
def test_folder_rejects_traversal(srv, monkeypatch, prof):
    calls = []
    monkeypatch.setattr(srv.subprocess, "Popen", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(srv.sys, "platform", "linux")
    sub = next(iter(srv.SUBDIRS))
    origin = {"Origin": f"http://127.0.0.1:{srv.PORT}"}   # same-origin, so CSRF doesn't mask the 400
    r = srv.app.test_client().post("/api/folder", json={"type": sub, "profile": prof}, headers=origin)
    assert r.status_code == 400 and calls == []


# ── yt-dlp freshness check (version compare + /api/info wiring; no network) ──
def test_ver_tuple_and_is_newer(srv):
    assert srv._ver_tuple("2026.11.03") == (2026, 11, 3)
    assert srv._ver_tuple("2026.11.03.1") == (2026, 11, 3, 1)
    assert srv._ver_tuple("") == ()
    assert srv._ver_tuple("garbage") == ()
    assert srv._is_newer("2026.12.01", "2026.11.03")
    assert srv._is_newer("2026.11.03.1", "2026.11.03")      # post-release hotfix
    assert not srv._is_newer("2026.11.03", "2026.11.03")
    assert not srv._is_newer("2026.10.01", "2026.11.03")
    assert not srv._is_newer("", "2026.11.03")              # unknown latest never nags
    assert not srv._is_newer("2026.12.01", "")

def test_engine_snapshot_flags_update_and_pending(srv, monkeypatch):
    monkeypatch.setattr(srv, "_ytdlp_age", lambda: ("2026.01.01", 300))
    monkeypatch.setitem(srv._engine_state, "latest", "2026.12.01")
    monkeypatch.setitem(srv._engine_state, "installed_pending", "")
    snap = srv._engine_snapshot()
    assert snap["ytdlp_update_available"] is True
    assert snap["ytdlp_pending_restart"] == ""
    # once the one-click update installed the latest, it's "restart", not "update"
    monkeypatch.setitem(srv._engine_state, "installed_pending", "2026.12.01")
    snap = srv._engine_snapshot()
    assert snap["ytdlp_update_available"] is False
    assert snap["ytdlp_pending_restart"] == "2026.12.01"

def test_check_engine_update_swallows_network_errors(srv, monkeypatch):
    def boom(timeout=10): raise OSError("offline")
    monkeypatch.setattr(srv, "_fetch_latest_ytdlp", boom)
    srv._check_engine_update()                               # must not raise
    assert "offline" in srv._engine_state["error"]

def test_api_info_reports_engine_fields(srv):
    with srv.app.test_client() as c:
        d = c.get("/api/info").get_json()
    for k in ("ytdlp_latest", "ytdlp_update_available", "ytdlp_pending_restart"):
        assert k in d


# ── storyboard previewer: busy vs. broken, and bad files aren't rebuilt nonstop ──
@pytest.fixture
def clip(srv, tmp_path, monkeypatch):
    p = tmp_path / "clip.mp4"
    p.write_bytes(b"0" * 100_000)
    monkeypatch.setattr(srv, "FFMPEG_EXE", p)          # only needs to exist
    srv._sheet_failed.clear()
    return p

def test_failed_sheet_is_not_rebuilt(srv, clip, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(srv, "_build_sheet", lambda *a: calls.append(1) or "failed")
    out = tmp_path / "a.jpg"
    assert srv._gen_sheet(clip, out, 10.0, 5, 6, 426, 240) == "failed"
    assert srv._gen_sheet(clip, out, 10.0, 5, 6, 426, 240) == "failed"
    assert len(calls) == 1

def test_superseded_sheet_reports_busy_and_can_be_retried(srv, clip, tmp_path, monkeypatch):
    def newer_request_arrives(*args):
        srv._sheet_latest[0] = "another.jpg"
        wanted = args[-1]
        return "ok" if wanted() else "busy"
    monkeypatch.setattr(srv, "_build_sheet", newer_request_arrives)
    out = tmp_path / "b.jpg"
    assert srv._gen_sheet(clip, out, 10.0, 5, 6, 426, 240) == "busy"
    assert out.name not in srv._sheet_failed and out.name not in srv._sheet_inflight
    assert srv._sheet_semaphore.acquire(blocking=False)
    srv._sheet_semaphore.release()

def test_busy_builder_does_not_hide_duration(srv, clip, monkeypatch):
    class Done: stderr = b"  Duration: 00:01:30.00, start: 0.0"
    monkeypatch.setattr(srv.subprocess, "run", lambda *a, **k: Done())
    assert srv._sheet_semaphore.acquire(blocking=False)
    try:
        assert srv._video_duration(clip, "x/clip.mp4", 1) == 90.0
    finally:
        srv._sheet_semaphore.release()


# ── saved (starred) clips ──
@pytest.fixture
def saved_clip(srv):
    p = srv.VIDEOS_ROOT / "someone" / "it's #1.mp4"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    srv._rebuild_lib()
    srv.SAVED_F.unlink(missing_ok=True)
    yield "someone/it's #1.mp4"
    srv.SAVED_F.unlink(missing_ok=True)
    p.unlink(missing_ok=True)
    srv._rebuild_lib()


def _save(srv, rel, on):
    return srv.app.test_client().post(
        "/api/triage/save", json={"rel": rel, "saved": on},
        headers={"Origin": f"http://{srv.HOST}:{srv.PORT}"})


def test_saved_clip_is_flagged_and_filterable(srv, saved_clip, monkeypatch):
    monkeypatch.setattr(srv, "_start_thumb_warmer", lambda: None)
    client = srv.app.test_client()
    assert client.get("/api/library2?saved=yes").get_json()["items"] == []
    assert _save(srv, saved_clip, True).get_json() == {"ok": True, "saved": True}
    rows = client.get("/api/library2?saved=yes").get_json()["items"]
    assert [(r["rel"], r["saved"]) for r in rows] == [(saved_clip, True)]
    _save(srv, saved_clip, False)
    assert client.get("/api/library2?saved=yes").get_json()["items"] == []


def test_save_needs_same_origin_and_a_real_file(srv, saved_clip):
    res = srv.app.test_client().post("/api/triage/save", json={"rel": saved_clip, "saved": True})
    assert res.status_code == 403
    assert _save(srv, "../server.py", True).get_json()["ok"] is False
    assert srv._load_saved() == set()


def test_unreadable_saved_list_is_not_overwritten(srv, saved_clip):
    srv.SAVED_F.parent.mkdir(parents=True, exist_ok=True)
    srv.SAVED_F.write_text("{broken", encoding="utf-8")
    assert _save(srv, saved_clip, True).get_json()["ok"] is False
    assert srv.SAVED_F.read_text(encoding="utf-8") == "{broken"


# ── deleting a video the player is still holding ──
def test_recycle_is_retried_until_the_file_is_released(srv, monkeypatch):
    calls = []
    monkeypatch.setattr(srv, "_recycle", lambda p: calls.append(p) or len(calls) == 3)
    assert srv._recycle_unlocked("x.mp4", tries=5, pause=0) is True
    assert len(calls) == 3


def test_recycle_gives_up_on_a_file_that_stays_locked(srv, monkeypatch):
    calls = []
    monkeypatch.setattr(srv, "_recycle", lambda p: calls.append(p) and False)
    assert srv._recycle_unlocked("x.mp4", tries=3, pause=0) is False
    assert len(calls) == 3


# ── the dashboard's library panel: cheap to ask for, however big the library is ──
def _library_tree(srv, tmp_path, monkeypatch):
    creator = tmp_path / "videos" / "someone"
    creator.mkdir(parents=True)
    for name in ("Album one (1) [ab].mp4", "Album one (2) [ab].mp4", "Album two.mp4", "Album three.mp4.part"):
        (creator / name).write_bytes(b"x")
    monkeypatch.setattr(srv, "DL_ROOT", tmp_path)
    monkeypatch.setitem(srv._lib_cache, "items", None)


def test_library_counts_finished_files_and_albums(srv, tmp_path, monkeypatch):
    _library_tree(srv, tmp_path, monkeypatch)
    [row] = srv._library_cached()
    assert (row["name"], row["type"], row["count"], row["albums_done"]) == ("someone", "video", 3, 2)


def test_library_requests_arriving_together_share_one_scan(srv, tmp_path, monkeypatch):
    import threading, time
    _library_tree(srv, tmp_path, monkeypatch)
    scans, real = [], srv._library_rows

    def slow_scan():
        scans.append(1)
        time.sleep(0.2)
        return real()

    monkeypatch.setattr(srv, "_library_rows", slow_scan)
    threads = [threading.Thread(target=srv._library_cached) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    srv._library_cached()                       # still fresh: no second pass
    assert len(scans) == 1


def test_opening_another_video_stops_the_old_storyboard(srv, tmp_path, monkeypatch):
    for name in ("a.mp4", "b.mp4"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(srv, "VIDEOS_ROOT", tmp_path)
    client = srv.app.test_client()
    srv._sheet_for[:] = ["window1", "a.mp4"]
    srv._sheet_latest[0] = "job"
    client.get("/media/a.mp4?v=window1").close()
    assert srv._sheet_latest[0] == "job"          # playing the clip being built: carry on
    client.get("/media/b.mp4?v=window2").close()
    client.get("/media/b.mp4").close()
    assert srv._sheet_latest[0] == "job"          # another window playing is none of our business
    client.get("/media/b.mp4?v=window1").close()
    assert srv._sheet_latest[0] == ""             # that window moved on: the build gives up


# ── the live view of a tagging pass ──
@pytest.fixture
def tagging(srv, tmp_path, monkeypatch):
    import json, time, types
    progress = tmp_path / "tag_progress.json"
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    monkeypatch.setattr(srv, "TAG_PROGRESS_F", progress, raising=False)
    monkeypatch.setattr(srv, "ML_PY", python)
    monkeypatch.setitem(srv._tagproc, "proc", None)
    started = []
    running = types.SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(srv.subprocess, "Popen", lambda *a, **k: started.append(a) or running)
    client = srv.app.test_client()

    def write(phase, age=0, done=7):
        progress.write_text(json.dumps({"phase": phase, "total": 20, "done": done, "recent": [],
                                        "started": 1, "updated": time.time() - age}), encoding="utf-8")

    return types.SimpleNamespace(
        write=write, started=started,
        status=lambda: client.get("/api/triage/status").get_json(),
        tag_now=lambda **body: client.post("/api/triage/tag", json=body,
                                           headers={"Origin": f"http://{srv.HOST}:{srv.PORT}"}).get_json())


def test_a_pass_from_before_an_app_restart_still_shows(tagging):
    tagging.write("tagging")
    j = tagging.status()
    assert j["tagging"] is True and j["progress"]["done"] == 7
    assert tagging.tag_now()["message"] == "tagging already running"
    assert tagging.started == []


def test_a_pass_that_died_is_reported_as_stopped(tagging):
    tagging.write("tagging", age=60)
    j = tagging.status()
    assert j["tagging"] is False and j["progress"]["phase"] == "stopped"


def test_old_results_are_not_shown_forever(tagging):
    tagging.write("done", age=3600)
    assert tagging.status()["progress"] is None


def test_tag_now_shows_progress_straight_away(tagging):
    tagging.write("done", age=30)              # left over from an earlier pass
    assert tagging.tag_now()["ok"] is True
    j = tagging.status()
    assert j["tagging"] is True and j["progress"]["phase"] == "looking"
    assert len(tagging.started) == 1


# ── delete everything the filters show ──
@pytest.fixture
def bulk(srv, tmp_path, monkeypatch):
    """A small library: two clips the checker flagged (one of them starred), one the user
    flagged, one with nothing in it."""
    import json, time
    monkeypatch.setattr(srv, "_start_thumb_warmer", lambda: None)
    srv.ML_DIR_APP.mkdir(exist_ok=True)
    removed = tmp_path / "removed.json"
    monkeypatch.setattr(srv, "REMOVED_FILE", removed)
    monkeypatch.setattr(srv, "_removed_urls", set())
    room = [10**12]
    monkeypatch.setattr(srv, "_bin_room", lambda where: room[0], raising=False)
    recycled = []

    def recycle_many(paths):
        recycled.extend(p.name for p in paths)
        for p in paths:
            p.unlink()
        return True

    monkeypatch.setattr(srv, "_recycle_many", recycle_many, raising=False)
    index, made = {}, []

    def clip(name, creator="bulkmaker", dick=True, source="model", toy=False):
        p = srv.VIDEOS_ROOT / creator / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 100)
        pathlib_side = p.with_name(p.name + ".tags.json")
        pathlib_side.write_text("{}", encoding="utf-8")
        made.extend([p, pathlib_side])
        index[f"{creator}/{name}"] = {"dick": {"present": dick, "source": source},
                                      "dildo": {"present": toy}}
        srv.TAGS_INDEX_F.write_text(json.dumps({"items": index}), encoding="utf-8")
        srv._tags_cache.update(mtime=-1.0, items={})
        srv._rebuild_lib()
        return p

    clips = {
        "guess": clip("aaa [AbCd1234-1].mp4"),
        "star": clip("bbb.mp4"),
        "mine": clip("ccc [ZzZz9999-1].mp4", source="user"),
        "clean": clip("ddd [ZzZz9999-2].mp4", dick=False),
    }
    srv._set_saved("bulkmaker/bbb.mp4", True)
    client = srv.app.test_client()
    own = {"Origin": f"http://{srv.HOST}:{srv.PORT}"}

    def preview(**filters):
        return client.post("/api/triage/bulk_preview", json=filters, headers=own).get_json()

    def delete(token, mode, confirm):
        r = client.post("/api/triage/bulk_delete", headers=own,
                        json={"token": token, "mode": mode, "confirm": confirm}).get_json()
        for _ in range(200):
            state = client.get("/api/triage/status").get_json().get("bulk")
            if not r.get("ok") or not state["running"]:
                break
            time.sleep(0.02)
        return r

    yield types.SimpleNamespace(clip=clip, clips=clips, preview=preview, delete=delete, room=room,
                                recycled=recycled, client=client, own=own,
                                status=lambda: client.get("/api/triage/status").get_json()["bulk"],
                                removed=lambda: set(srv._removed_urls))
    for p in made:
        p.unlink(missing_ok=True)
    srv.SAVED_F.unlink(missing_ok=True)
    srv.TAGS_INDEX_F.unlink(missing_ok=True)
    srv._tags_cache.update(mtime=-1.0, items={})
    srv._rebuild_lib()


def test_preview_counts_what_the_filter_shows_and_keeps_saved_clips(bulk):
    j = bulk.preview(dick="yes")
    assert (j["count"], j["bytes"], j["mine"], j["guessed"], j["kept_saved"]) == (2, 200, 1, 1, 1)
    assert bulk.preview(dick="yes", reviewed="yes")["count"] == 1      # only the user's own marks


def test_without_a_filter_nothing_is_offered(bulk):
    j = bulk.preview()
    assert j["ok"] is False and "filter" in j["error"]


def test_the_number_must_be_typed_back(bulk):
    j = bulk.preview(dick="yes")
    assert bulk.delete(j["token"], "recycle", 999)["ok"] is False
    assert bulk.delete("made-up", "recycle", 2)["ok"] is False
    assert all(p.exists() for p in bulk.clips.values())


def test_recycle_is_refused_when_the_bin_cannot_hold_it_all(bulk):
    bulk.room[0] = 150                                 # two clips are 200 bytes
    j = bulk.preview(dick="yes")
    assert j["bin_fits"] is False
    r = bulk.delete(j["token"], "recycle", 2)
    assert r["ok"] is False and "Recycle Bin" in r["error"]
    assert all(p.exists() for p in bulk.clips.values()) and bulk.recycled == []


def test_deleting_takes_the_matching_clips_and_nothing_else(bulk, srv):
    j = bulk.preview(dick="yes")
    assert bulk.delete(j["token"], "recycle", 2)["ok"] is True
    c = bulk.clips
    assert not c["guess"].exists() and not c["mine"].exists()
    assert c["star"].exists() and c["clean"].exists()
    assert len(bulk.recycled) == 4                     # the two videos and their tag files
    state = bulk.status()
    assert (state["total"], state["deleted"], state["failed"]) == (2, 2, 0)
    assert sorted(srv._load_tags_index()) == ["bulkmaker/bbb.mp4", "bulkmaker/ddd [ZzZz9999-2].mp4"]


def test_a_post_with_nothing_left_is_not_downloaded_again(bulk):
    j = bulk.preview(dick="yes")
    bulk.delete(j["token"], "permanent", 2)
    assert not bulk.clips["guess"].exists() and bulk.recycled == []
    # ZzZz9999 still has a clip on disk, so it stays eligible
    assert bulk.removed() == {"https://www.erome.com/a/AbCd1234"}


def test_bulk_endpoints_refuse_other_sites(bulk):
    for route in ("/api/triage/bulk_preview", "/api/triage/bulk_delete"):
        assert bulk.client.post(route, json={"dick": "yes"}, headers=EVIL).status_code == 403


def test_a_creator_too_big_for_the_bin_is_not_silently_wiped(bulk):
    bulk.room[0] = 150
    j = bulk.client.post("/api/triage/delete_creator", json={"creator": "bulkmaker"},
                         headers=bulk.own).get_json()
    assert j["ok"] is False and "Recycle Bin" in j["error"]
    assert bulk.clips["guess"].exists()


def test_a_recheck_can_be_started_from_the_app(tagging):
    assert tagging.tag_now(recheck=True)["ok"] is True
    assert "--recheck" in tagging.started[0][0]
    assert tagging.status()["progress"]["mode"] == "recheck"


def test_an_ordinary_pass_does_not_recheck(tagging):
    tagging.tag_now()
    assert "--recheck" not in tagging.started[0][0]


# ── found by an independent review of the delete code ──
def test_a_folder_name_is_never_deleted_as_if_it_were_a_clip(bulk, srv):
    for rel in ("", ".", "bulkmaker"):
        j = bulk.client.post("/api/triage/delete", json={"rels": [rel]}, headers=bulk.own).get_json()
        assert j["deleted"] == []
    assert all(p.exists() for p in bulk.clips.values()) and bulk.recycled == []


def test_a_different_file_at_the_same_path_is_left_alone(bulk):
    j = bulk.preview(dick="yes")
    bulk.clips["guess"].write_bytes(b"a new download" * 20)
    bulk.delete(j["token"], "permanent", 2)
    assert bulk.clips["guess"].exists() and not bulk.clips["mine"].exists()
    assert (bulk.status()["deleted"], bulk.status()["failed"]) == (1, 1)


def test_a_clip_saved_after_the_preview_is_kept(bulk, srv):
    j = bulk.preview(dick="yes")
    srv._set_saved("bulkmaker/ccc [ZzZz9999-1].mp4", True)
    bulk.delete(j["token"], "permanent", 2)
    assert bulk.clips["mine"].exists() and not bulk.clips["guess"].exists()
    assert (bulk.status()["deleted"], bulk.status()["kept"]) == (1, 1)


def test_the_bin_check_counts_the_tag_files_too(bulk):
    bulk.room[0] = 201                         # the videos are 200 bytes, with tag files 204
    assert bulk.preview(dick="yes")["bin_fits"] is False


def test_recycling_stops_if_the_bin_fills_up_on_the_way(bulk, srv, monkeypatch):
    monkeypatch.setattr(srv, "_BULK_CHUNK", 1)
    j = bulk.preview(dick="yes")
    rooms = iter([10**9, 10**9, 0])            # at confirm, first batch, second batch
    monkeypatch.setattr(srv, "_bin_room", lambda where: next(rooms, 0))
    bulk.delete(j["token"], "recycle", 2)
    assert (bulk.status()["deleted"], bulk.status()["failed"]) == (1, 1)
    assert sum(p.exists() for p in (bulk.clips["guess"], bulk.clips["mine"])) == 1


def test_a_retry_does_not_take_a_file_that_reappeared(bulk, srv, monkeypatch):
    def half_done(paths):
        for p in paths:
            p.unlink()
        paths[0].write_bytes(b"downloaded again" * 20)
        return False
    monkeypatch.setattr(srv, "_recycle_many", half_done)
    monkeypatch.setattr(srv, "_recycle", lambda p: p.unlink() or True)
    j = bulk.preview(dick="yes")
    bulk.delete(j["token"], "recycle", 2)
    assert bulk.status()["failed"] == 1
    assert sum(p.exists() for p in (bulk.clips["guess"], bulk.clips["mine"])) == 1


def test_a_video_that_will_not_delete_keeps_its_tag_file(bulk, srv, monkeypatch):
    locked = bulk.clips["guess"]
    real = srv._destroy

    def destroy(path):
        if path.name == locked.name:
            raise PermissionError("in use")
        real(path)

    monkeypatch.setattr(srv, "_destroy", destroy)
    j = bulk.preview(dick="yes")
    bulk.delete(j["token"], "permanent", 2)
    assert locked.exists() and locked.with_name(locked.name + ".tags.json").exists()
    assert f"bulkmaker/{locked.name}" in srv._load_tags_index()


def test_a_file_that_cannot_be_looked_at_is_not_counted_as_deleted(bulk, srv, monkeypatch):
    j = bulk.preview(dick="yes")
    real = srv._stamp
    monkeypatch.setattr(srv, "_stamp", lambda p: None if p.name.startswith("aaa") else real(p))
    bulk.delete(j["token"], "permanent", 2)
    assert (bulk.status()["deleted"], bulk.status()["failed"]) == (1, 1)
    assert "bulkmaker/aaa [AbCd1234-1].mp4" in srv._load_tags_index()


def test_a_search_that_matches_every_video_is_not_a_filter(bulk):
    j = bulk.preview(q=".mp4")
    assert j["ok"] is False and "every video" in j["error"]


def test_a_failure_while_tidying_up_does_not_wedge_the_next_delete(bulk, srv, monkeypatch):
    def broken(rels):
        raise OSError("disk full")
    monkeypatch.setattr(srv, "_forget_emptied_posts", broken)
    j = bulk.preview(dick="yes")
    bulk.delete(j["token"], "permanent", 2)
    assert bulk.status()["running"] is False


# ── second review pass ──
def test_a_recycle_that_windows_cancelled_is_not_reported_as_deleted(bulk, srv, monkeypatch):
    monkeypatch.setattr(srv, "_recycle_many", lambda paths: True)     # "fine", but nothing went
    monkeypatch.setattr(srv.time, "sleep", lambda s: None)
    rel = "bulkmaker/ddd [ZzZz9999-2].mp4"
    j = bulk.client.post("/api/triage/delete", json={"rels": [rel]}, headers=bulk.own).get_json()
    assert (j["deleted"], j["failed"]) == ([], [rel])
    assert rel in srv._load_tags_index() and bulk.clips["clean"].exists()


def test_a_file_already_missing_is_not_treated_as_our_deletion(bulk):
    j = bulk.preview(dick="yes")
    bulk.clips["guess"].unlink()
    bulk.delete(j["token"], "permanent", 2)
    state = bulk.status()
    assert (state["deleted"], state["missing"], state["failed"]) == (1, 1, 0)
    assert bulk.removed() == set()


def test_saved_clips_are_not_also_counted_as_failures(bulk, srv, monkeypatch):
    j = bulk.preview(dick="yes")
    srv._set_saved("bulkmaker/ccc [ZzZz9999-1].mp4", True)
    rooms = iter([10**9, 0])
    monkeypatch.setattr(srv, "_bin_room", lambda where: next(rooms, 0))
    bulk.delete(j["token"], "recycle", 2)
    state = bulk.status()
    assert (state["deleted"], state["kept"], state["failed"]) == (0, 1, 1)


def test_a_clip_cannot_be_saved_while_it_is_being_deleted(bulk, srv, monkeypatch):
    answers = []

    def save_during(paths):
        if not answers:
            answers.append(bulk.client.post("/api/triage/save", headers=bulk.own, json={
                "rel": "bulkmaker/ccc [ZzZz9999-1].mp4", "saved": True}).get_json())
        for p in paths:
            p.unlink()
        return True

    monkeypatch.setattr(srv, "_recycle_many", save_during)
    j = bulk.preview(dick="yes")
    bulk.delete(j["token"], "recycle", 2)
    assert answers[0]["ok"] is False and "being deleted" in answers[0]["error"]


# ── dicks, toys and neither are separate piles ──
def test_each_pile_holds_only_its_own(bulk):
    bulk.clip("toy.mp4", dick=False, toy=True)
    bulk.clip("both.mp4", dick=True, toy=True)

    def names(pile):
        j = bulk.client.get(f"/api/library2?dick={pile}&limit=300", headers=bulk.own).get_json()
        return sorted(r["rel"].split("/")[-1].split()[0] for r in j["items"]
                      if r["creator"] == "bulkmaker")

    assert names("toy") == ["toy.mp4"]
    assert "both.mp4" in names("yes") and "toy.mp4" not in names("yes")
    assert names("no") == ["ddd"]                  # neither a dick nor a toy


def test_the_toy_pile_can_be_deleted_without_touching_dicks(bulk):
    toy = bulk.clip("toy.mp4", dick=False, toy=True)
    both = bulk.clip("both.mp4", dick=True, toy=True)
    j = bulk.preview(dick="toy")
    assert j["count"] == 1
    bulk.delete(j["token"], "permanent", 1)
    assert not toy.exists() and both.exists()


def test_the_feet_view_shows_clips_with_bare_feet(bulk, srv):
    import json
    p = bulk.clip("toes.mp4", dick=False)
    data = json.loads(srv.TAGS_INDEX_F.read_text(encoding="utf-8"))
    data["items"]["bulkmaker/toes.mp4"]["labels"] = {"FEET_EXPOSED": 0.7}
    data["items"]["bulkmaker/bbb.mp4"]["labels"] = {"FEET_EXPOSED": 0.4}     # too unsure
    srv.TAGS_INDEX_F.write_text(json.dumps(data), encoding="utf-8")
    srv._tags_cache.update(mtime=-1.0, items={})
    j = bulk.client.get("/api/library2?feet=yes&limit=300", headers=bulk.own).get_json()
    assert [r["rel"] for r in j["items"]] == ["bulkmaker/toes.mp4"]
    assert bulk.preview(feet="yes")["count"] == 1 and p.exists()


def _mark_feet(bulk, rel, on, headers=None):
    return bulk.client.post("/api/triage/feet", json={"rel": rel, "on": on},
                            headers=bulk.own if headers is None else headers)


def _feet_shown(bulk):
    j = bulk.client.get("/api/library2?feet=yes&limit=300", headers=bulk.own).get_json()
    return sorted(r["rel"] for r in j["items"] if r["creator"] == "bulkmaker")


def test_my_feet_mark_beats_the_detector(bulk, srv):
    import json
    bulk.clip("toes.mp4", dick=False)
    wrong = "bulkmaker/toes.mp4"
    data = json.loads(srv.TAGS_INDEX_F.read_text(encoding="utf-8"))
    data["items"][wrong]["labels"] = {"FEET_EXPOSED": 0.9}
    srv.TAGS_INDEX_F.write_text(json.dumps(data), encoding="utf-8")
    srv._tags_cache.update(mtime=-1.0, items={})
    missed = "bulkmaker/bbb.mp4"
    try:
        assert _mark_feet(bulk, missed, True).get_json() == {"ok": True, "feet": True}
        assert _mark_feet(bulk, wrong, False).get_json() == {"ok": True, "feet": False}
        assert _feet_shown(bulk) == [missed]
        assert bulk.preview(feet="yes", creator="bulkmaker")["kept_saved"] == 1   # bbb is starred
        rows = bulk.client.get("/api/library2?limit=300", headers=bulk.own).get_json()["items"]
        feet = {r["rel"]: r["feet"] for r in rows if r["creator"] == "bulkmaker"}
        assert feet[missed] is True and feet[wrong] is False
    finally:
        srv.FEET_F.unlink(missing_ok=True)


def test_a_feet_mark_leaves_the_dick_verdict_alone(bulk, srv):
    side = bulk.clips["guess"].with_name(bulk.clips["guess"].name + ".tags.json")
    before = side.read_text(encoding="utf-8"), srv.TAGS_INDEX_F.read_text(encoding="utf-8")
    labels = srv.USER_LABELS_F.read_bytes() if srv.USER_LABELS_F.exists() else None
    try:
        assert _mark_feet(bulk, "bulkmaker/aaa [AbCd1234-1].mp4", True).get_json()["ok"]
        assert (side.read_text(encoding="utf-8"),
                srv.TAGS_INDEX_F.read_text(encoding="utf-8")) == before
        assert (srv.USER_LABELS_F.read_bytes() if srv.USER_LABELS_F.exists() else None) == labels
    finally:
        srv.FEET_F.unlink(missing_ok=True)


def test_feet_marks_are_only_taken_from_the_app_for_real_clips(bulk, srv):
    assert _mark_feet(bulk, "bulkmaker/bbb.mp4", True, headers={}).status_code == 403
    assert _mark_feet(bulk, "bulkmaker/nope.mp4", True).get_json()["ok"] is False
    assert not srv.FEET_F.exists()


def test_an_unreadable_feet_list_blocks_deleting_by_feet(bulk, srv):
    srv.FEET_F.write_text("{not json", encoding="utf-8")
    try:
        assert bulk.preview(feet="yes")["ok"] is False           # would ignore "no feet" marks
        assert _mark_feet(bulk, "bulkmaker/bbb.mp4", True).get_json()["ok"] is False
        assert srv.FEET_F.read_text(encoding="utf-8") == "{not json"
    finally:
        srv.FEET_F.unlink(missing_ok=True)


def test_a_big_list_of_duplicate_sets_still_loads_quickly(bulk, srv, monkeypatch):
    import time
    files = {f"many/{n}.mp4": ((100, n), 0) for n in range(10000)}
    rels = list(files)
    groups = [{"id": str(n), "keep": rels[n], "members": rels[n:n + 2], "identical": [],
               "identical_keep": None, "saved": set(), "marks": {}, "files": files}
              for n in range(0, len(rels), 2)]
    monkeypatch.setattr(srv, "_dup_groups", lambda: groups)
    began = time.perf_counter()
    j = bulk.client.get("/api/duplicates?limit=1", headers=bulk.own).get_json()
    assert time.perf_counter() - began < 2
    assert j["total_groups"] == 5000
    assert j["spare"]["all"] == {"count": 5000, "bytes": 500000}


# ── the Telegram push waits for the checks ──
@pytest.fixture
def pusher(srv, tmp_path, monkeypatch):
    import queue
    monkeypatch.setattr(srv, "TG_ENABLED", True)
    monkeypatch.setattr(srv, "TG_HOLD_F", tmp_path / "telegram_hold.json", raising=False)
    monkeypatch.setattr(srv, "_tg_hold", {}, raising=False)
    monkeypatch.setattr(srv, "_tg_queue", queue.Queue())
    asked = []
    verdicts = {}

    def run_gate(files):
        asked.append(list(files))
        return {f: verdicts.get(f, {"verdict": "clear"}) for f in files}

    monkeypatch.setattr(srv, "_run_gate", run_gate, raising=False)

    def video(name):
        p = tmp_path / name
        p.write_bytes(b"x" * 10)
        return p

    def queued():
        out = []
        while not srv._tg_queue.empty():
            out.append(srv._tg_queue.get_nowait()[0])
        return out

    yield types.SimpleNamespace(video=video, asked=asked, verdicts=verdicts, queued=queued)


# ── downloads pause when the drive is nearly full, and carry on by themselves ──
def _free(srv, monkeypatch, gb):
    GB = 1024 ** 3
    monkeypatch.setattr(srv.shutil, "disk_usage",
                        lambda p: types.SimpleNamespace(total=100 * GB, used=(100 - gb) * GB, free=int(gb * GB)))


def test_downloads_pause_when_free_space_is_under_the_floor(srv, monkeypatch):
    monkeypatch.setattr(srv, "MIN_FREE_BYTES", 20 * 1024 ** 3, raising=False)
    _free(srv, monkeypatch, 5)
    assert srv._disk_low() is True
    _free(srv, monkeypatch, 50)
    assert srv._disk_low() is False


def test_a_floor_of_zero_turns_the_pause_off(srv, monkeypatch):
    monkeypatch.setattr(srv, "MIN_FREE_BYTES", 0, raising=False)
    _free(srv, monkeypatch, 0.1)
    assert srv._disk_low() is False


def test_the_worker_waits_for_space_then_carries_on(srv, monkeypatch):
    monkeypatch.setattr(srv, "MIN_FREE_BYTES", 20 * 1024 ** 3, raising=False)
    levels = iter([1, 1, 1, 40])                        # free GB at each look
    GB = 1024 ** 3
    monkeypatch.setattr(srv.shutil, "disk_usage",
                        lambda p: types.SimpleNamespace(total=100 * GB, used=0, free=int(next(levels) * GB)))
    naps = []
    srv._wait_for_space(nap=lambda s: naps.append(s))
    assert len(naps) == 3                               # it slept while low, then went on
    assert srv._low_disk["paused"] is False


def test_the_disk_pill_reports_a_pause(srv, monkeypatch):
    monkeypatch.setattr(srv, "MIN_FREE_BYTES", 20 * 1024 ** 3, raising=False)
    _free(srv, monkeypatch, 5)
    r = srv._disk_report(0)
    assert r["paused"] is True and r["min_free"] == 20 * 1024 ** 3
    _free(srv, monkeypatch, 50)
    assert srv._disk_report(0)["paused"] is False


# ── Telegram albums: up to 10 cleared videos go out as one grouped post ──
class _FakeTG:
    """Stands in for the Telethon client: records every send, can be told to fail."""
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    async def send_file(self, entity, file, caption=None, **kw):
        self.calls.append((file, caption))
        err = self.fail(file) if self.fail else None
        if err:
            raise err


@pytest.fixture
def album(srv, pusher, monkeypatch):
    monkeypatch.setattr(srv, "TG_DELETE_AFTER", True)
    monkeypatch.setattr(srv, "_TG_RETRY_SLEEP", 0, raising=False)
    monkeypatch.setattr(srv, "TG_ALBUM_WAIT", 0.05, raising=False)
    monkeypatch.setattr(srv, "_tg_state", dict(srv._tg_state, sent=0, failed=0, error=""))
    import asyncio
    return types.SimpleNamespace(
        run=lambda client, batch: asyncio.run(srv._tg_send_batch(client, "chat", batch)),
        videos=lambda n: [pusher.video(f"v{i}.mp4") for i in range(n)])


def test_an_album_takes_ten_at_a_time_and_leaves_the_rest(srv, pusher, album):
    vids = album.videos(25)
    for v in vids:
        srv._tg_queue.put((str(v), "cap"))
    first = srv._tg_queue.get()
    batch = srv._tg_take_batch(first)
    assert len(batch) == 10 and batch[0] == first
    assert srv._tg_queue.qsize() == 15


def test_a_short_album_goes_out_rather_than_waiting_for_ten(srv, pusher, album):
    for v in album.videos(3):
        srv._tg_queue.put((str(v), "cap"))
    batch = srv._tg_take_batch(srv._tg_queue.get())
    assert len(batch) == 3


def test_ten_videos_are_sent_as_one_album_and_deleted_after(srv, pusher, album):
    vids = album.videos(10)
    tg = _FakeTG()
    album.run(tg, [(str(v), "cap") for v in vids])
    assert len(tg.calls) == 1 and tg.calls[0][0] == [str(v) for v in vids]
    assert all(not v.exists() for v in vids)
    assert srv._tg_state["sent"] == 10 and srv._tg_state["failed"] == 0


def test_a_lone_video_is_sent_as_a_plain_file(srv, pusher, album):
    (v,) = album.videos(1)
    tg = _FakeTG()
    album.run(tg, [(str(v), "cap")])
    assert tg.calls[0][0] == str(v) and not v.exists()


def test_several_albums_upload_at_the_same_time(srv, pusher, album):
    import asyncio
    for v in album.videos(40):
        srv._tg_queue.put((str(v), "cap"))
    live = {"now": 0, "most": 0}

    class Slow(_FakeTG):
        async def send_file(self, entity, file, caption=None, **kw):
            live["now"] += 1; live["most"] = max(live["most"], live["now"])
            await asyncio.sleep(0.05)
            live["now"] -= 1
            await super().send_file(entity, file, caption=caption, **kw)

    tg = Slow()
    asyncio.run(srv._tg_pump(tg, "chat", lanes=4, until_empty=True))
    assert live["most"] == 4                       # four albums in flight together
    assert len(tg.calls) == 4 and all(len(c[0]) == 10 for c in tg.calls)
    assert srv._tg_state["sent"] == 40


def test_upload_lanes_follow_the_setting_up_to_sixteen(srv):
    assert srv._tg_lanes(16) == 16                 # sixteen albums at once is allowed
    assert srv._tg_lanes(12) == 12
    assert srv._tg_lanes(99) == 16                 # more than the cap is cut down
    assert srv._tg_lanes(0) == 4 and srv._tg_lanes(None) == 4 and srv._tg_lanes("x") == 4
    assert srv._tg_lanes(-3) == 1                  # never fewer than one


def test_sixteen_albums_really_upload_at_the_same_time(srv, pusher, album):
    import asyncio
    for v in album.videos(170):
        srv._tg_queue.put((str(v), "cap"))
    live = {"now": 0, "most": 0}

    class Slow(_FakeTG):
        async def send_file(self, entity, file, caption=None, **kw):
            live["now"] += 1; live["most"] = max(live["most"], live["now"])
            await asyncio.sleep(0.05)
            live["now"] -= 1
            await super().send_file(entity, file, caption=caption, **kw)

    asyncio.run(srv._tg_pump(Slow(), "chat", lanes=16, until_empty=True))
    assert live["most"] == 16
    assert srv._tg_state["sent"] == 170


def test_one_lane_still_sends_everything_in_order(srv, pusher, album):
    import asyncio
    vids = album.videos(12)
    for v in vids:
        srv._tg_queue.put((str(v), "cap"))
    tg = _FakeTG()
    asyncio.run(srv._tg_pump(tg, "chat", lanes=1, until_empty=True))
    assert [len(c[0]) for c in tg.calls] == [10, 2]


def test_a_lane_that_hits_an_unexpected_error_does_not_stop_the_others(srv, pusher, album, monkeypatch):
    import asyncio
    for v in album.videos(20):
        srv._tg_queue.put((str(v), "cap"))
    real, boom = srv._tg_send_batch, {"first": True}

    async def flaky(client, entity, batch):
        if boom["first"]:
            boom["first"] = False
            raise RuntimeError("unexpected")
        await real(client, entity, batch)

    monkeypatch.setattr(srv, "_tg_send_batch", flaky)
    tg = _FakeTG()
    asyncio.run(srv._tg_pump(tg, "chat", lanes=2, until_empty=True))
    assert srv._tg_state["sent"] == 10             # the other lane's album still went out


def test_a_bad_video_does_not_hold_back_the_rest_of_its_album(srv, pusher, album):
    vids = album.videos(4)
    bad = str(vids[2])
    tg = _FakeTG(fail=lambda f: RuntimeError("too big") if (isinstance(f, list) or f == bad) else None)
    album.run(tg, [(str(v), "cap") for v in vids])
    assert [v.exists() for v in vids] == [False, False, True, False]
    assert srv._tg_state["sent"] == 3 and srv._tg_state["failed"] == 1


def test_nothing_is_deleted_until_the_album_is_confirmed(srv, pusher, album):
    vids = album.videos(3)
    tg = _FakeTG(fail=lambda f: RuntimeError("down"))
    album.run(tg, [(str(v), "cap") for v in vids])
    assert all(v.exists() for v in vids) and srv._tg_state["failed"] == 3


def test_missing_files_are_skipped_and_the_rest_still_go(srv, pusher, album):
    vids = album.videos(3)
    vids[1].unlink()
    tg = _FakeTG()
    album.run(tg, [(str(v), "cap") for v in vids])
    assert tg.calls[0][0] == [str(vids[0]), str(vids[2])]


def test_uploaded_videos_stay_when_delete_after_is_off(srv, pusher, album, monkeypatch):
    monkeypatch.setattr(srv, "TG_DELETE_AFTER", False)
    vids = album.videos(2)
    album.run(_FakeTG(), [(str(v), "cap") for v in vids])
    assert all(v.exists() for v in vids)


def test_a_finished_download_is_held_not_sent(pusher, srv):
    v = pusher.video("a.mp4")
    srv._tg_enqueue(v, "cap")
    assert pusher.queued() == [] and str(v) in srv._tg_hold
    assert srv._tg_state["held"] == 1


def test_a_cleared_video_is_queued_and_stays_listed_until_it_is_uploaded(pusher, srv):
    v = pusher.video("a.mp4")
    srv._tg_enqueue(v, "cap")
    srv._gate_once()
    assert pusher.queued() == [str(v)]
    assert srv._tg_hold[str(v)]["state"] == "cleared" and srv._tg_state["held"] == 0


def test_cleared_videos_are_queued_again_after_a_restart(pusher, srv):
    a, b, c = pusher.video("a.mp4"), pusher.video("b.mp4"), pusher.video("c.mp4")
    for v in (a, b, c):
        srv._tg_enqueue(v, "cap")
    pusher.verdicts[str(c)] = {"verdict": "duplicate", "of": "x.mp4"}
    srv._gate_once()
    assert sorted(pusher.queued()) == sorted([str(a), str(b)])      # the queue is lost on a restart...
    srv._tg_hold.clear()
    srv._hold_load()                                               # ...but the saved list brings them back
    assert sorted(pusher.queued()) == sorted([str(a), str(b)])
    assert srv._tg_hold[str(c)]["state"] == "duplicate"


def test_an_uploaded_video_leaves_the_saved_list_and_a_failed_one_stays(srv, pusher, album):
    ok, bad = album.videos(2)
    for v in (ok, bad):
        srv._tg_hold[str(v)] = {"caption": "c", "state": "cleared", "tries": 0, "since": 0}
    tg = _FakeTG(fail=lambda f: RuntimeError("no") if (isinstance(f, list) or f == str(bad)) else None)
    album.run(tg, [(str(ok), "c"), (str(bad), "c")])
    assert str(ok) not in srv._tg_hold and srv._tg_hold[str(bad)]["state"] == "cleared"
    saved = json.loads(srv.TG_HOLD_F.read_text(encoding="utf-8"))
    assert str(ok) not in saved and str(bad) in saved


def test_a_duplicate_stays_on_the_pc_and_is_not_asked_about_again(pusher, srv):
    v = pusher.video("a.mp4")
    pusher.verdicts[str(v)] = {"verdict": "duplicate", "of": "maker/other.mp4"}
    srv._tg_enqueue(v, "cap")
    srv._gate_once()
    assert pusher.queued() == [] and v.exists()
    assert srv._tg_hold[str(v)]["state"] == "duplicate"
    assert srv._tg_state["duplicates"] == 1 and srv._tg_state["held"] == 0
    srv._gate_once()
    assert len(pusher.asked) == 1


def test_a_video_that_could_not_be_checked_is_retried_a_few_times_then_left(pusher, srv):
    v = pusher.video("a.mp4")
    pusher.verdicts[str(v)] = {"verdict": "unchecked"}
    srv._tg_enqueue(v, "cap")
    for _ in range(6):
        srv._gate_once()
    assert pusher.queued() == [] and len(pusher.asked) == 3
    assert srv._tg_hold[str(v)]["state"] == "unchecked"


def test_a_video_that_has_gone_is_forgotten(pusher, srv):
    v = pusher.video("a.mp4")
    srv._tg_enqueue(v, "cap")
    v.unlink()
    pusher.verdicts[str(v)] = {"verdict": "gone"}
    srv._gate_once()
    assert srv._tg_hold == {} and pusher.queued() == []


def test_a_gate_that_fails_sends_nothing(pusher, srv, monkeypatch):
    v = pusher.video("a.mp4")
    srv._tg_enqueue(v, "cap")
    def broken(files):
        raise RuntimeError("no ml tools")
    monkeypatch.setattr(srv, "_run_gate", broken)
    srv._gate_once()
    assert pusher.queued() == [] and srv._tg_hold[str(v)]["state"] == "waiting"


def _found(pusher, srv, name, present, sure=False, mine=None):
    v = pusher.video(name)
    pusher.verdicts[str(v)] = {"verdict": "clear", "dick": {"present": present, "sure": sure, "mine": mine}}
    srv._tg_enqueue(v, "cap")
    return v


@pytest.fixture
def binned(srv, monkeypatch):
    gone = []

    def recycle_many(paths):
        gone.extend(p.name for p in paths)
        for p in paths:
            p.unlink(missing_ok=True)
        return True

    monkeypatch.setattr(srv, "_recycle_many", recycle_many)
    monkeypatch.setattr(srv, "_bin_room", lambda where: 10**12)
    return gone


def test_a_video_the_tagger_is_sure_has_a_dick_is_deleted_not_sent(pusher, srv, binned):
    v = _found(pusher, srv, "a.mp4", present=True, sure=True)
    srv._gate_once()
    assert pusher.queued() == [] and not v.exists() and srv._tg_hold == {}
    assert srv._tg_state["auto_deleted"] == 1


def test_a_video_the_tagger_is_unsure_about_waits_for_my_check(pusher, srv, binned):
    v = _found(pusher, srv, "a.mp4", present=True, sure=False)
    srv._gate_once()
    assert pusher.queued() == [] and v.exists()
    assert srv._tg_hold[str(v)]["state"] == "verify" and srv._tg_state["verify"] == 1
    srv._gate_once()
    assert len(pusher.asked) == 1                    # not asked about again until I answer


def test_a_video_with_no_dick_is_sent(pusher, srv, binned):
    v = _found(pusher, srv, "a.mp4", present=False)
    srv._gate_once()
    assert pusher.queued() == [str(v)] and v.exists()


def test_after_my_check_real_is_deleted_and_the_rest_are_sent(pusher, srv, binned):
    real = _found(pusher, srv, "real.mp4", present=True)
    toy = _found(pusher, srv, "toy.mp4", present=True)
    none = _found(pusher, srv, "none.mp4", present=True)
    srv._gate_once()
    assert all(srv._tg_hold[str(p)]["state"] == "verify" for p in (real, toy, none))
    for p, mark in ((real, "real"), (toy, "dildo"), (none, "none")):
        pusher.verdicts[str(p)] = {"verdict": "clear", "dick": {"present": mark == "real", "sure": True, "mine": mark}}
        srv._hold_recheck(str(p))
    srv._gate_once()
    assert sorted(pusher.queued()) == sorted([str(toy), str(none)])
    assert not real.exists() and toy.exists() and none.exists()


def test_a_delete_that_fails_keeps_the_video(pusher, srv, monkeypatch):
    v = _found(pusher, srv, "a.mp4", present=True, sure=True)
    monkeypatch.setattr(srv, "_recycle_many", lambda paths: False)
    monkeypatch.setattr(srv, "_bin_room", lambda where: 10**12)
    srv._gate_once()
    assert v.exists() and pusher.queued() == [] and srv._tg_hold[str(v)]["state"] == "unchecked"


def test_a_delete_too_big_for_the_bin_is_not_attempted(pusher, srv, monkeypatch):
    v = _found(pusher, srv, "a.mp4", present=True, sure=True)
    monkeypatch.setattr(srv, "_recycle_many", lambda paths: pytest.fail("must not delete"))
    monkeypatch.setattr(srv, "_bin_room", lambda where: 1)
    srv._gate_once()
    assert v.exists() and srv._tg_hold[str(v)]["state"] == "unchecked"


def test_marking_a_clip_in_the_app_puts_it_back_in_the_tunnel(pusher, srv, monkeypatch):
    import pathlib
    v = srv.VIDEOS_ROOT / "gate" / "a.mp4"
    v.parent.mkdir(parents=True, exist_ok=True)
    v.write_bytes(b"x" * 10)
    try:
        srv._tg_hold[str(v)] = {"caption": "c", "since": 1, "state": "verify", "tries": 0}
        monkeypatch.setattr(srv, "_spawn_learner", lambda force_train=False: True)
        monkeypatch.setattr(srv, "USER_LABELS_F", srv.ML_DIR_APP / "user_labels_gate_test.jsonl")
        c = srv.app.test_client()
        r = c.post("/api/triage/label", json={"rel": "gate/a.mp4", "label": "none"},
                   headers={"Origin": f"http://{srv.HOST}:{srv.PORT}"}).get_json()
        assert r["ok"] and srv._tg_hold[str(v)]["state"] == "waiting"
    finally:
        v.unlink(missing_ok=True)
        pathlib.Path(str(v) + ".tags.json").unlink(missing_ok=True)
        srv.USER_LABELS_F.unlink(missing_ok=True)


def test_the_library_can_show_only_what_is_waiting_for_my_check(pusher, srv):
    import json
    v = srv.VIDEOS_ROOT / "gate" / "wait.mp4"
    other = srv.VIDEOS_ROOT / "gate" / "other.mp4"
    v.parent.mkdir(parents=True, exist_ok=True)
    for p in (v, other):
        p.write_bytes(b"x" * 10)
    try:
        srv._tg_hold[str(v)] = {"caption": "c", "since": 1, "state": "verify", "tries": 0}
        srv._tg_hold[str(other)] = {"caption": "c", "since": 1, "state": "duplicate", "tries": 0}
        srv._rebuild_lib()
        j = srv.app.test_client().get("/api/library2?reviewed=verify&limit=300").get_json()
        assert [r["rel"] for r in j["items"]] == ["gate/wait.mp4"]
    finally:
        v.unlink(missing_ok=True)
        other.unlink(missing_ok=True)
        srv._rebuild_lib()


def test_the_oldest_library_videos_can_be_fed_into_the_tunnel(pusher, srv):
    import os, pathlib
    made = []
    try:
        for n, name in enumerate(["old1.mp4", "old2.mp4", "old3.mp4", "new1.mp4"]):
            p = srv.VIDEOS_ROOT / "tunnel" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x" * 10)
            os.utime(p, (1_000_000 + n, 1_000_000 + n))
            made.append(p)
        srv._set_saved("tunnel/old1.mp4", True)             # saved clips are never sent or deleted
        srv._rebuild_lib()
        c, own = srv.app.test_client(), {"Origin": f"http://{srv.HOST}:{srv.PORT}"}
        assert c.post("/api/telegram/send_library", json={"count": 2}).status_code == 403
        j = c.post("/api/telegram/send_library", json={"count": 2, "under": "tunnel"}, headers=own).get_json()
        assert j["ok"] and j["added"] == 2
        assert sorted(pathlib.Path(k).name for k in srv._tg_hold) == ["old2.mp4", "old3.mp4"]
        j = c.post("/api/telegram/send_library", json={"count": 2, "under": "tunnel"}, headers=own).get_json()
        assert j["added"] == 1 and sorted(pathlib.Path(k).name for k in srv._tg_hold) == [
            "new1.mp4", "old2.mp4", "old3.mp4"]               # none twice, the saved one never
        assert c.post("/api/telegram/send_library", json={"count": 0}, headers=own).get_json()["ok"] is False
    finally:
        srv._set_saved("tunnel/old1.mp4", False)
        for p in made:
            p.unlink(missing_ok=True)
        srv._rebuild_lib()


def test_nothing_is_fed_in_when_telegram_is_off(pusher, srv, monkeypatch):
    monkeypatch.setattr(srv, "TG_ENABLED", False)
    r = srv.app.test_client().post("/api/telegram/send_library", json={"count": 5},
                                   headers={"Origin": f"http://{srv.HOST}:{srv.PORT}"}).get_json()
    assert r["ok"] is False and srv._tg_hold == {}


@pytest.fixture
def held(pusher, srv):
    """Videos in every state of the tunnel, under the library so they have a rel path."""
    made = {}
    for name, state in [("dup", "duplicate"), ("unc", "unchecked"), ("ver", "verify"),
                        ("wait", "waiting"), ("done", "cleared")]:
        p = srv.VIDEOS_ROOT / "heldtest" / f"{name}.mp4"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 2048)
        srv._tg_hold[str(p)] = {"caption": name, "since": 1, "state": state, "tries": 2}
        made[name] = p
    srv._tg_hold[str(made["dup"])]["of"] = str(srv.VIDEOS_ROOT / "heldtest" / "orig.mp4")
    srv._hold_count()
    own = {"Origin": f"http://{srv.HOST}:{srv.PORT}"}
    yield types.SimpleNamespace(files=made, own=own, client=srv.app.test_client())
    for p in made.values():
        p.unlink(missing_ok=True)


def test_the_held_videos_are_listed_with_why_they_are_held(held, srv):
    j = held.client.get("/api/telegram/held").get_json()
    assert j["ok"] and j["counts"] == {"duplicate": 1, "unchecked": 1, "verify": 1}
    by = {r["rel"]: r for r in j["items"]}
    assert sorted(by) == ["heldtest/dup.mp4", "heldtest/unc.mp4", "heldtest/ver.mp4"]   # not waiting, not cleared
    assert by["heldtest/dup.mp4"]["state"] == "duplicate" and by["heldtest/dup.mp4"]["size"] == 2048
    assert by["heldtest/dup.mp4"]["of"] == "heldtest/orig.mp4"
    assert j["total"] == 3
    only = held.client.get("/api/telegram/held?state=unchecked").get_json()
    assert [r["rel"] for r in only["items"]] == ["heldtest/unc.mp4"] and only["total"] == 1


def test_a_held_video_can_be_sent_anyway(held, srv, pusher):
    path = held.client.post("/api/telegram/held/act", json={"action": "send", "rels": ["heldtest/dup.mp4"]})
    assert path.status_code == 403                          # needs the app's own page
    j = held.client.post("/api/telegram/held/act", headers=held.own,
                         json={"action": "send", "rels": ["heldtest/dup.mp4"]}).get_json()
    assert j["ok"] and j["done"] == 1
    assert srv._tg_hold[str(held.files["dup"])]["state"] == "cleared"
    assert pusher.queued() == [str(held.files["dup"])]
    assert srv._tg_hold[str(held.files["unc"])]["state"] == "unchecked"      # the others stay put
    assert srv._tg_state["duplicates"] == 0 and srv._tg_state["unchecked"] == 1


def test_a_whole_group_can_be_sent_at_once(held, srv, pusher):
    j = held.client.post("/api/telegram/held/act", headers=held.own,
                         json={"action": "send", "state": "unchecked"}).get_json()
    assert j["done"] == 1 and pusher.queued() == [str(held.files["unc"])]
    assert srv._tg_hold[str(held.files["dup"])]["state"] == "duplicate"
    assert held.client.post("/api/telegram/held/act", headers=held.own,
                            json={"action": "send"}).get_json()["ok"] is False   # which ones?


def test_a_held_video_can_be_checked_again_or_left_alone(held, srv, pusher):
    act = lambda **kw: held.client.post("/api/telegram/held/act", headers=held.own, json=kw).get_json()
    assert act(action="recheck", rels=["heldtest/unc.mp4"])["done"] == 1
    assert srv._tg_hold[str(held.files["unc"])]["state"] == "waiting" and srv._tg_hold[str(held.files["unc"])]["tries"] == 0
    assert act(action="dismiss", rels=["heldtest/dup.mp4"])["done"] == 1
    assert str(held.files["dup"]) not in srv._tg_hold and held.files["dup"].exists()   # kept here, never sent
    assert pusher.queued() == []


def test_only_held_videos_can_be_acted_on(held, srv, pusher):
    j = held.client.post("/api/telegram/held/act", headers=held.own,
                         json={"action": "dismiss", "rels": ["heldtest/done.mp4", "heldtest/wait.mp4", "nothere.mp4"]}).get_json()
    assert j["done"] == 0
    assert srv._tg_hold[str(held.files["done"])]["state"] == "cleared"
    assert srv._tg_hold[str(held.files["wait"])]["state"] == "waiting"
    assert held.client.post("/api/telegram/held/act", headers=held.own,
                            json={"action": "burn", "state": "duplicate"}).get_json()["ok"] is False


def test_held_videos_that_are_gone_are_dropped_instead_of_sent(held, srv, pusher):
    held.files["ver"].unlink()
    j = held.client.post("/api/telegram/held/act", headers=held.own,
                         json={"action": "send", "rels": ["heldtest/ver.mp4"]}).get_json()
    assert j["done"] == 0 and j["gone"] == 1
    assert str(held.files["ver"]) not in srv._tg_hold and pusher.queued() == []


def test_held_videos_survive_a_restart(pusher, srv):
    v = pusher.video("a.mp4")
    srv._tg_enqueue(v, "cap")
    srv._tg_hold.clear()
    srv._hold_load()
    assert str(v) in srv._tg_hold


def test_a_feet_scan_can_be_started_from_the_app(tagging):
    assert tagging.tag_now(feet=True)["ok"] is True
    assert "--feet" in tagging.started[0][0] and "--recheck" not in tagging.started[0][0]
    assert tagging.status()["progress"]["mode"] == "feet"


# ── duplicates ──
@pytest.fixture
def dupes(bulk, srv, tmp_path, monkeypatch):
    """Two groups: an original with a smaller re-save and an exact copy, and a second pair."""
    import json
    monkeypatch.setattr(srv, "DELETE_LOG", tmp_path / "delete_log.jsonl", raising=False)

    def sized(name, size):
        p = bulk.clip(name, dick=False)
        p.write_bytes(b"x" * size)
        srv._rebuild_lib()
        return p

    files = {"big": sized("big.mp4", 900), "small": sized("small.mp4", 400),
             "twin": sized("twin.mp4", 900), "other": sized("other.mp4", 500),
             "again": sized("again.mp4", 300)}
    rel = lambda k: f"bulkmaker/{files[k].name}"

    def found():
        stamps = {rel(k): [p.stat().st_size, int(p.stat().st_mtime)] for k, p in files.items()}
        (srv.ML_DIR_APP / "duplicates.json").write_text(json.dumps({"scanned": 1, "stamps": stamps, "groups": [
            {"videos": [rel("big"), rel("twin"), rel("small")], "identical": [rel("big"), rel("twin")]},
            {"videos": [rel("other"), rel("again")], "identical": []}]}), encoding="utf-8")

    found()
    view = lambda: bulk.client.get("/api/duplicates", headers=bulk.own).get_json()

    def post(route, **body):
        return bulk.client.post(f"/api/duplicates/{route}", json=body, headers=bulk.own).get_json()

    def clear(**body):
        j = post("preview", **body)
        if j.get("ok"):
            bulk.delete(j["token"], "permanent", j["count"])
        return j

    yield types.SimpleNamespace(files=files, rel=rel, view=view, post=post, clear=clear)
    for name in ("duplicates.json", "dup_ignore.json", "dup_progress.json", "user_labels.jsonl"):
        (srv.ML_DIR_APP / name).unlink(missing_ok=True)


def _keepers(view):
    return [v["rel"].split("/")[-1] for g in view["groups"] for v in g["videos"] if v["keep"]]


def test_the_biggest_copy_is_kept_unless_you_marked_or_saved_another(dupes, srv):
    assert _keepers(dupes.view())[1] == "other.mp4"
    srv.USER_LABELS_F.write_text('{"rel": "%s", "label": "real"}\n' % dupes.rel("again"), encoding="utf-8")
    assert _keepers(dupes.view())[1] == "again.mp4"
    srv._set_saved(dupes.rel("small"), True)
    assert _keepers(dupes.view())[0] == "small.mp4"


def test_clearing_identical_copies_leaves_the_look_alikes(dupes):
    assert dupes.clear(which="identical")["count"] == 1
    f = dupes.files
    assert [k for k in f if not f[k].exists()] == ["twin"] or [k for k in f if not f[k].exists()] == ["big"]
    assert f["small"].exists() and f["other"].exists() and f["again"].exists()


def test_the_copy_marked_keep_is_never_the_one_deleted(dupes, srv):
    import json, os
    big, twin = dupes.files["big"], dupes.files["twin"]
    st = big.stat()
    os.utime(twin, ns=(st.st_atime_ns, st.st_mtime_ns))     # a copy that kept the same date: a tie
    results = srv.ML_DIR_APP / "duplicates.json"
    data = json.loads(results.read_text(encoding="utf-8"))
    data["stamps"][dupes.rel("twin")] = [900, int(st.st_mtime)]
    data["groups"][0]["identical"] = [dupes.rel("twin"), dupes.rel("big")]
    results.write_text(json.dumps(data), encoding="utf-8")
    keep = _keepers(dupes.view())[0]
    assert dupes.clear(which="identical")["count"] == 1
    assert (big.parent / keep).exists()


def test_clearing_everything_leaves_one_of_each(dupes, srv):
    assert dupes.clear(which="all")["count"] == 3
    f = dupes.files
    assert f["other"].exists() and not f["again"].exists() and not f["small"].exists()
    assert f["big"].exists() != f["twin"].exists()
    assert dupes.view()["groups"] == []
    assert len(srv.DELETE_LOG.read_text(encoding="utf-8").splitlines()) == 3


def test_one_group_can_be_cleared_alone(dupes):
    second = dupes.view()["groups"][1]["id"]
    assert dupes.clear(which="all", id=second)["count"] == 1
    assert dupes.files["small"].exists() and not dupes.files["again"].exists()


def test_not_a_duplicate_is_remembered_and_never_cleared(dupes):
    second = dupes.view()["groups"][1]["id"]
    assert dupes.post("ignore", id=second)["ok"] is True
    assert len(dupes.view()["groups"]) == 1
    dupes.clear(which="all")
    assert dupes.files["other"].exists() and dupes.files["again"].exists()


def test_nothing_is_deleted_if_the_copy_being_kept_has_gone(dupes, bulk):
    j = dupes.post("preview", which="all", id=dupes.view()["groups"][1]["id"])
    dupes.files["other"].unlink()
    bulk.delete(j["token"], "permanent", 1)
    assert dupes.files["again"].exists()


def test_a_duplicate_scan_can_be_started_from_the_app(tagging, srv):
    post = lambda: tagging.status  # noqa: E731
    client = srv.app.test_client()
    own = {"Origin": f"http://{srv.HOST}:{srv.PORT}"}
    assert client.post("/api/duplicates/scan", headers=own).get_json()["ok"] is True
    assert tagging.started[0][0][1].endswith("find_duplicates.py")
    assert client.get("/api/duplicates", headers=own).get_json()["running"] is True
    client.post("/api/duplicates/scan", headers=own)
    assert len(tagging.started) == 1
    (srv.ML_DIR_APP / "dup_progress.json").unlink(missing_ok=True)


def test_duplicate_endpoints_refuse_other_sites(srv):
    client = srv.app.test_client()
    for route in ("scan", "ignore", "preview"):
        assert client.post(f"/api/duplicates/{route}", json={}, headers=EVIL).status_code == 403


def test_a_single_delete_is_logged_too(bulk, srv, tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "DELETE_LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(srv, "_recycle", lambda p: p.unlink() or True)
    rel = "bulkmaker/ddd [ZzZz9999-2].mp4"
    bulk.client.post("/api/triage/delete", json={"rels": [rel]}, headers=bulk.own)
    assert rel in (tmp_path / "log.jsonl").read_text(encoding="utf-8")


def test_a_file_that_changed_since_the_scan_is_no_longer_called_a_duplicate(dupes):
    dupes.files["again"].write_bytes(b"replaced by another video" * 30)
    assert [len(g["videos"]) for g in dupes.view()["groups"]] == [3]


# ── second review of the duplicate code ──
def test_identical_copies_outside_the_group_are_not_touched(dupes, srv):
    import json
    path = srv.ML_DIR_APP / "duplicates.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    big, twin, small = data["groups"][0]["videos"]
    other, again = data["groups"][1]["videos"]
    data["groups"][0]["identical"] = [big, twin, other]     # "other" belongs to the second group
    path.write_text(json.dumps(data), encoding="utf-8")
    dupes.clear(which="identical", id=dupes.view()["groups"][0]["id"])
    assert dupes.files["other"].exists()


def test_a_group_marked_not_duplicates_while_counting_is_not_offered(dupes, srv, monkeypatch):
    gid = dupes.view()["groups"][1]["id"]
    real = srv._picks_not_learned

    def ignore_midway(rels):
        dupes.post("ignore", id=gid)
        return real(rels)

    monkeypatch.setattr(srv, "_picks_not_learned", ignore_midway)
    j = dupes.post("preview", which="all", id=gid)
    assert j["ok"] is False and "changed" in j["error"]


def test_a_clip_cannot_be_saved_once_its_batch_has_started(dupes, bulk, srv, monkeypatch):
    real, answers = srv._load_saved, []

    def save_while_reading():
        out = real()
        if not answers and srv._bulk["state"] and srv._bulk["state"]["running"]:
            answers.append(None)
            answers[0] = bulk.client.post("/api/triage/save", headers=bulk.own, json={
                "rel": dupes.rel("again"), "saved": True}).get_json()
        return out

    j = dupes.post("preview", which="all", id=dupes.view()["groups"][1]["id"])
    monkeypatch.setattr(srv, "_load_saved", save_while_reading)
    bulk.delete(j["token"], "permanent", 1)
    assert answers[0]["ok"] is False and "being deleted" in answers[0]["error"]


def test_marks_that_cannot_be_read_stop_the_view(dupes, srv):
    srv.USER_LABELS_F.mkdir()                               # exists, but can't be read as a file
    try:
        assert dupes.view()["ok"] is False
        assert dupes.post("preview", which="all")["ok"] is False
    finally:
        srv.USER_LABELS_F.rmdir()


# ── gzip page fetches (erome's listing pages shrink ~5x when asked for gzip) ──────────
import gzip, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Pages:
    """A tiny stand-in for an erome listing page that answers gzip when asked for it."""
    def __init__(self):
        self.page = ("<html>" + "album " * 4000 + "</html>").encode()
        self.seen_accept_encoding = []
        site = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def do_GET(self):
                site.seen_accept_encoding.append(self.headers.get("Accept-Encoding", ""))
                raw = site.page
                self.send_response(200)
                if "gzip" in self.headers.get("Accept-Encoding", ""):
                    raw = gzip.compress(raw); self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(raw))); self.end_headers()
                self.wfile.write(raw)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self): self.httpd.shutdown(); self.httpd.server_close()


@pytest.fixture()
def pages():
    p = _Pages()
    yield p
    p.close()


def test_pages_are_asked_for_gzip_and_come_back_readable(srv, pages):
    html = srv._http_get(pages.base + "/page")
    assert html == pages.page.decode()                        # decompressed, byte for byte
    assert "gzip" in pages.seen_accept_encoding[0]            # and we really did ask for it


def test_a_plain_page_still_reads_when_the_server_ignores_gzip(srv, pages, monkeypatch):
    orig = srv.urllib.request.Request
    monkeypatch.setattr(srv.urllib.request, "Request",
                        lambda url, headers=None, **k: orig(url, headers={x: y for x, y in (headers or {}).items()
                                                                          if x.lower() != "accept-encoding"}, **k))
    assert srv._http_get(pages.base + "/page") == pages.page.decode()
