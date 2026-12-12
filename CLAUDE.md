# UNI — Universal Downloader

Local, single-user media downloader + library triage tool. Flask + yt-dlp, packaged as a
Windows PyInstaller exe. Everything runs on `127.0.0.1` — nothing is exposed to the network.

## The app has two "faces" (toggle in the topbar)
1. **Downloader** — paste a page/profile/playlist URL → grab everything at highest quality into a
   titled folder under `downloads/videos/<creator>/`. yt-dlp + curl_cffi; Mega via megatools;
   optional Telegram send.
2. **Library / Triage** — a fast in-app browser over `downloads/videos` that shows each clip's
   "actual dick" ML detection, with instant preview, teach-the-checker active learning, and
   one-click delete to the **Recycle Bin** (reversible). Replaces slow Explorer triage.

## Layout
- `source/` — the app. `source/server.py` (Flask + all backend), `source/static/index.html`
  (entire frontend, one file), `source/launcher.py` (tkinter control panel; `make_server(...,
  threaded=True)`; opens the UI in the user's DEFAULT browser via `webbrowser.open`).
- `ml/` — the ML pipeline, **separate venv** (`ml/.venv`, Python 3.14). Torch-free: nudenet
  (ONNX presence) + CLIP ViT-B/32 vision ONNX + sklearn head (dick-vs-dildo). Frames via bundled
  ffmpeg. Private data (dataset/crops/model/thumbs/labels/tags_index) is gitignored.
- Runtime data (gitignored): `downloads/`, `_work/`, state JSONs, cookies, `ml/dataset/`, etc.

## Runtime facts
- Server: single-process werkzeug dev server, one thread per connection. Port **9898**, host
  `127.0.0.1`. App opens in the user's own browser (has H.264), NOT the Claude pane.
- Real Python = `py -3.14`. ML venv python = `D:\Coding thingy2\UNI\ml\.venv\Scripts\python.exe`
  (bare `python` is a broken WindowsApps stub).
- Thumbnails: ffmpeg frame-grab, cached in `ml/thumbs` keyed by md5(rel:mtime).
- Clips are H.264 + AAC, faststart. `/media` = `send_file(conditional=True)` → 206 Range.

## Frontend vs backend changes — IMPORTANT
- **`source/static/index.html` is served live from disk** by the running exe → HTML/JS/CSS changes
  take effect on a **page reload, NO rebuild**. (Tell the user to hard-refresh Ctrl+F5.)
- **`source/server.py` (Python) changes REQUIRE a rebuild + redeploy.**

## Build & deploy (run from `source/`)
```
py -3.14 -m PyInstaller --clean --noconfirm --onefile --windowed --name "Universal_Downloader" \
  --icon "icon.ico" --add-data "static;static" --add-data "icon.ico;." \
  --collect-all yt_dlp --collect-all curl_cffi --collect-all telethon "launcher.py"
```
Then: `Stop-Process -Name Universal_Downloader -Force`; confirm 0 remain; copy
`source/dist/Universal_Downloader.exe` → `D:\Coding thingy2\UNI\Universal_Downloader.exe`
(retry loop — the exe briefly locks the file); relaunch from `D:\Coding thingy2\UNI`; poll
`http://127.0.0.1:9898/api/info` for the version/ready line. Build is ~56 MB.
Validate before building: `py -3.14 -c "import ast; ast.parse(open('source/server.py',encoding='utf-8').read())"`
and `node -e` over the inline `<script>` blocks of index.html.

## Hard rules
- **NEVER `git add -A` in this repo.** Private data (crops from the user's videos, tags_index,
  labels) is only protected by .gitignore + discipline. Stage explicit pathspecs only.
- Repo is **PUBLIC**, source-only: https://github.com/Ghost999-dot/universal-downloader (`main`).
- Commit/push only when asked. Git commit messages with `"` / `'` get mangled by Windows arg
  parsing (even in PS here-strings) → use `git commit -F <msgfile>`.
- Deletes default to the **Recycle Bin** (ctypes SHFileOperationW + FOF_ALLOWUNDO) — reversible.
- The downloaded media is the user's OWN. It is read by ML/ffmpeg tooling, never executed.
- Never handle Telegram 2FA / Mega passwords — the user enters those.
- On Windows, verify file ops with PowerShell, not the Bash tool (its FS view can be stale).

## Perf notes (already fixed; keep in mind)
- `/thumb` is NON-blocking (cached-or-fast-404 + warmer queue) — never run ffmpeg in a request.
- Heavy background children (download workers, ffmpeg, tagger) run at BELOW_NORMAL CPU priority
  so `/media` streaming stays responsive while downloads run.
- Teaching a clip (keys 1/2/3) hides it + advances; "Not taught by me" feed filter = `reviewed=no`.
