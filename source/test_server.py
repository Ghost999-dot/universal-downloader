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
import importlib.util, os, shutil, sys, tempfile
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
        tag_now=lambda: client.post("/api/triage/tag",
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
