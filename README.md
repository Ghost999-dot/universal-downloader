<div align="center">

<img src="ud-icon.svg" width="88" alt="Universal Downloader logo">

# Universal Downloader

**A local Flask + yt-dlp media downloader with a browser userscript that sends links straight to it.**
Batch queue with priority tiers, disk-fit checks, title/poster blocklists, integrity verification, and one-click grabbing from your browser — including Twitter/X.

![python](https://img.shields.io/badge/python-3.11%2B-3776ab)
![framework](https://img.shields.io/badge/flask-yt--dlp-000)
![license](https://img.shields.io/badge/license-MIT-brightgreen)
![platform](https://img.shields.io/badge/windows-PyInstaller-0078d6)

by **[ELO (Ghost999-dot)](https://github.com/Ghost999-dot)**

</div>

<p align="center"><img src="docs/screenshot.png" width="920" alt="Universal Downloader UI"><br><sub>Everything funnels into one queue — grabber sites <em>and</em> X/Twitter — each download tagged with its destination folder (📁 <code>videos/&lt;creator&gt;</code>). Creators, thumbnails and URLs shown are placeholders.</sub></p>

> **Heads-up:** this repo is the **app source only**. Your runtime data — `config.json`, `server_state.json`, `cookies.txt`, `telegram.session`, the `downloads/` folder — is git-ignored and never published. Start from `config.example.json`.

---

## What it does

- **Local download server** on `http://127.0.0.1:9898` that takes a URL and downloads it with **yt-dlp** (video/audio/images), naming and foldering by creator.
- **Kill-able child-process workers** — each download runs in its own process the parent can cancel cleanly; a configurable worker pool (`max_workers`) with **priority tiers** (single posts jump ahead of big profile scrapes).
- **Browser userscript** (`userscript.user.js`) that adds a grab bubble / right-click / hotkey on allow-listed sites **and** one-click download buttons on **Twitter/X**, routing everything to the app.
- **Smart queue extras:** disk-space fit check before large queues, duplicate/dedup handling, title keyword + whole-word blocklists, per-poster blocklist, picture-only-album skipping, and post-download **integrity verification** with auto-heal.
- **Optional Telegram push** (Telethon user session, 2 GB limit) to mirror finished files to a chat.
- Ships as a single **PyInstaller** `--onefile --windowed` exe.

## Repository layout

| Path | What |
|------|------|
| `source/server.py` | the whole Flask backend + download engine |
| `source/static/index.html` | the web UI (served live; no rebuild for UI tweaks) |
| `source/launcher.py` | PyInstaller entry point |
| `source/icon.ico` | app icon (regenerate with `source/make_icon.py`, needs Pillow) |
| `source/Build EXE.bat` | one-shot build helper |
| `.github/workflows/rebuild-on-ytdlp-release.yml` | daily check: rebuilds the exe and publishes a GitHub release whenever a new yt-dlp ships |
| `userscript.user.js` | the browser userscript (Grabber + Twitter) the app serves at `/userscript.user.js` |
| `ud-icon.svg` | the logo |
| `config.example.json` | copy to `config.json` and edit |
| `requirements.txt` / `requirements-dev.txt` | pinned runtime deps / + pytest, PyInstaller, Pillow |
| `.github/workflows/ci.yml` | CI: pytest on Windows + Linux, userscript syntax check |

## Run from source

```bash
pip install -r requirements.txt
cd source
python launcher.py
```
Then open <http://127.0.0.1:9898>.

## Build the exe (Windows)

Double-click `source/Build EXE.bat`. It installs the pinned deps from `requirements-dev.txt`, regenerates `icon.ico` with `make_icon.py`, runs PyInstaller, and drops `Universal_Downloader.exe` in the repo root. Pass `auto` (`"Build EXE.bat" auto`) to skip the final pause when scripting it.

Doing it by hand instead:

```bat
pip install -r requirements-dev.txt
cd source
python -m PyInstaller --clean --noconfirm --onefile --windowed ^
  --name "Universal_Downloader" --icon "icon.ico" ^
  --add-data "static;static" --add-data "icon.ico;." ^
  --collect-all yt_dlp --collect-all curl_cffi --collect-all telethon ^
  "launcher.py"
```
Copy `dist/Universal_Downloader.exe` next to your `config.json` and run it.
> The frontend is served **live** from `source/static/index.html`, so HTML/JS tweaks don't need a rebuild — only backend (`server.py`) changes do.

## Tests, CI and dependency updates

```bash
pip install -r requirements-dev.txt
python -m pytest source/test_server.py -v
node --check userscript.user.js
```
GitHub Actions runs the same checks on every push and PR. Dependencies are pinned, and Dependabot opens a weekly PR when Flask, yt-dlp, curl_cffi or Telethon ship a new release, so CI tells you whether the bump is safe before you rebuild. yt-dlp in particular moves fast and site extractors break without it, so merge those PRs promptly.

## The userscript

Install once from the running app:

```
http://127.0.0.1:9898/userscript.user.js
```

- **Allow-listed sites** (edit in the Tampermonkey menu): a floating ⬇ bubble, plus Shift/Alt/Ctrl + Right-Click to send video / audio / image, and **Alt+Shift+D** to toggle a site.
- **Twitter/X:** download buttons on tweets, per-image, and in the media tab — it resolves the media in your logged-in session and POSTs each file to the app.

## Config

Copy `config.example.json` → `config.json`. Notable keys:

| Key | Meaning |
|-----|---------|
| `max_workers` | parallel downloads (rate-limited sites 403 if too high) |
| `block_keywords` / `block_words` | title filters (substring / whole-word) |
| `block_posters` | creators to skip entirely |
| `skip_image_only_albums` | don't queue albums that have zero videos |
| `verify_after_download` / `verify_auto_heal` | integrity scan + re-download broken files |
| `telegram_api_id` / `telegram_api_hash` / `telegram_chat` | optional Telegram mirroring (leave blank to disable) |

## HTTP API (localhost only)

`POST /api/download` `{url, format, audio_only, quality}` · `GET /api/jobs` · `GET /api/info` · `POST /api/jobs/cancel_all` · `POST /api/blocklist` · … (see `server.py`).

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for the full version history.

## License

MIT — © 2026 ELO (Ghost999-dot). See [LICENSE](LICENSE).
