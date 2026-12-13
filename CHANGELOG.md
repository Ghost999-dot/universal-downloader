# Changelog

All notable changes to **Universal Downloader** (the app, the web UI, and the browser userscript).

The userscript version is tracked in its `@version` header; the current release is **1.9.2**.
Dates are `YYYY-MM-DD`.

---

## [Unreleased]

### Security
- **Cross-site guard now covers every control endpoint.** `/api/jobs/cancel_all`,
  `/api/jobs/retry_failed`, `/api/jobs/<id>/retry` and `/api/folder` reject requests from other
  origins (403), so a random web page can no longer cancel or retry your queue or pop open folders.
  The dashboard, launcher and `/api/download` (userscript bubble) are unaffected.
- **`/api/folder` rejects path traversal.** The `profile` field must be a single folder name; values
  containing `..`, `/`, `\` or `:` now get a 400 instead of resolving outside the downloads folder.

### Engine freshness
- **yt-dlp update check.** On launch (and every 12 h after) the app asks PyPI for the latest yt-dlp.
  The engine badge in the header now says `⬆ <version>` when a newer one is out, `restart to load` once
  the one-click update has installed it, and turns green when you're current regardless of age. Turn it
  off with `"check_engine_updates": false` in `config.json`. `/api/info` gains `ytdlp_latest`,
  `ytdlp_update_available`, `ytdlp_pending_restart`, `ytdlp_checked_at`, `ytdlp_check_error`.
- **Auto-rebuilt exe.** A scheduled GitHub Action checks PyPI daily and, when a new yt-dlp lands, runs
  the tests, builds `Universal_Downloader.exe` on Windows with that yt-dlp pinned, and publishes it as a
  release tagged `exe-ytdlp-<version>` (with a SHA-256). Can also be run by hand, with a force option.

### Preview reliability & player redesign
- **Fixed the "black screen, nothing loads" bug in Library ▸ Triage.** Opening several uncached clips
  back-to-back (hitting **Next**, or tagging fast with the **1/2/3** teach keys, which auto-advance)
  could occasionally make the whole app look frozen. Root cause: sprite-sheet/HLS generation had no cap
  on how many ffmpeg jobs could run at once, so enough of them starting together could exhaust the
  server's entire thread pool — even an unrelated `/api/info` poll would hang. Generation is now capped
  to 2 concurrent jobs with a short fail-fast timeout, and a single stuck ffmpeg process (seen hanging on
  an otherwise-tiny clip) can no longer hold a slot for minutes — its timeout dropped from 120s/900s to
  30s/120s.
- **Fixed a DOM-ordering race in the Video.js mount** that could permanently strand playback (stuck
  loading forever, no error) when a new preview was opened before the previous one's player had fully
  attached.
- **Restyled the triage previewer** to a dark, slim theme — amber primary actions ("Play video"), muted
  dark pill buttons for Next/Player app/Close, softer green/red teach buttons — replacing the old purple
  block buttons. Added a live time/quality readout under the player and a pulsing indicator while a
  storyboard preview is still generating, so a multi-second wait no longer looks frozen.

---

## [1.9.2] — 2026-10-06 — Auto-versioning

- **Maintenance republish** so Tampermonkey reliably offers the update (served `@version` is now
  strictly newer than any installed 1.9.1). No functional changes to downloading since 1.9.1.
- **Automatic version bumping from now on.** A tracked git pre-commit hook (`.githooks/pre-commit`,
  wired via `core.hooksPath`) increments the userscript's `@version` patch number on every commit that
  touches `userscript.user.js` — unless you already bumped it manually in that commit. Since the app
  live-serves the file and the script's `@updateURL` points at the app, every shipped change now
  propagates to Tampermonkey without anyone remembering to bump. Drop the same hook into any other
  userscript repo to get the same behaviour.

---

## [1.9.1] — 2026-10-06 — Quality picker + site coverage

### Userscript

- **Download quality picker.** New Tampermonkey menu command **🎚 Download quality** cycles through
  `1080 → 720 → 480 → 360 → best` and persists the choice (`GM_setValue`). Every grab — grabber sites
  *and* X/Twitter — now sends the chosen `quality` to the app, which caps the yt-dlp format accordingly
  (`height<=<q>`).
- **Default quality is now 1080**, falling back to 720 or lower automatically when 1080 isn't available.
- **Grabber allow-list now matches the originals.** Folded in the full site list from the MagicPH grabber
  plus Pure Fun's Pornhub `.org` mirrors, so the one script covers everything the separate scripts did:
  erome, ebonybaddies, pornhub(+premium) `.com`/`.org`, youporn(gay), redtube, tube8, thumbzilla,
  onlyfans, xhamster, xnxx, xvideos, 91porn, hqporner, spankbang, porntrex, analdin, porn00, sxyprn,
  eporner, youjizz. A one-time migration (`allow_migrated_v3`) folds these into any saved custom list
  without clobbering it.
  - **Safety note:** only the *domain lists and safe features* were taken from those scripts. None of the
    third-party scripts' bundled analytics/affiliate/redirect code (e.g. Pure Fun's `OverseaNavigation`
    adware) was copied.

### Backend

- **eporner downloads no longer get skipped.** The global `max_filesize` cap was silently aborting long
  videos (e.g. a 79-minute file past the 2 GB cap). Tier-0 (single-post) grabs and eporner are now
  exempt from both the pre-download size cap and the post-download size-based deletion.
- **Profile album counter fixed.** `_disk_album_ids` was counting distinct albums by an `[id]` filename
  tag, but many files are saved as `Title (N).mp4` with no id — so big profiles read as "1". It now
  groups by album *title* (stripping the trailing ` (N)` index and ` [id]` tag). Example: CumDolls went
  from a reported 1 → 285.

---

## [1.7.0] — 2026-09-27 — Per-profile counter + TWITTER foldering

### Web UI

- **Per-profile completion counter** on download cards: a centered pill (e.g. `6 / 675`) showing how many
  of a creator's albums are done versus the profile's total. Works on active downloads too, and patches
  live via `updateCard`.
- Counter reads **disk vs. online profile total**: `done` = distinct albums already on disk under
  `downloads/videos/<creator>` (cached ~20s); `total` = the creator's online profile count, filled in the
  background. The overall progress bar uses a session-peak denominator so it stops jumping backward.
- **Destination folder** shown on every card — a right-aligned `📁 videos/<creator>` in the card title
  row — so you can see where each file is going before it lands.

### Backend

- **All X/Twitter media now routes into one `videos/TWITTER/` folder**, regardless of author.
- **X downloads are named after the post** (author + tweet text, sanitized) with an `[id]` suffix for
  uniqueness, instead of a generic media id.
- Ran a one-time cleanup sweep consolidating the previously scattered Twitter files into `TWITTER/`.
- `profile_done.json` added to `.gitignore` (runtime state).

---

## [1.6.1] — 2026-09-26 — X/Twitter via XEnhancer capture, routed to the app

### Userscript

- **Folded in XEnhancer's safe features** (MIT, credited in-code) as a `TwitterExtras` module:
  - **Absolute-timestamp reformatting** on tweets, with a **"Time format settings"** menu dialog to pick
    the format.
  - **Simplify (narrow-feed) mode**, toggled from a menu command (`x_simplify_mode`).
- **X/Twitter downloads now use passive XHR capture.** A hook on `XMLHttpRequest` (`hookXHR` /
  `extractMedia`) scans X's own JSON responses for `extended_entities` media and stashes them in a
  `mediaMap` (with author name, handle, and tweet text). Clicking a download button resolves media
  capture-first, with a GraphQL `fetchJson` fallback.
- **Captured media is sent to the app** (`POST /api/download` with a `title`), not saved via the browser —
  so X media flows through the same queue, foldering, naming, and integrity-verification pipeline as
  everything else. (This is the key difference from stock XEnhancer, which saves in-browser.)

---

## [1.5.x] — 2026-09-26 — Destination folders + docs

### Web UI

- Download cards show the **destination folder**; moved it to the right side of the card title row for a
  cleaner layout.

### Docs

- Added README screenshots. All are **public-safe mocks** — real app chrome with placeholder cards
  (including an X-sourced card); no real creators, thumbnails, or URLs.

### Fixes

- `.gitignore`: moved inline `# ...` comments onto their own lines — a trailing comment was becoming part
  of the ignore pattern and breaking it.

---

## [1.0.0] — 2026-09-26 — Initial public release

First public source release of **Universal Downloader**: a local Flask + yt-dlp media downloader with a
companion browser userscript.

- **Local download server** on `http://127.0.0.1:9898` that takes a URL and downloads it with yt-dlp
  (video / audio / images), foldering and naming by creator.
- **Kill-able child-process workers** with a configurable pool (`max_workers`) and **priority tiers**
  (single posts jump ahead of large profile scrapes).
- **Browser userscript** (`userscript.user.js`): a floating ⬇ grab bubble, modifier + right-click to send
  video/audio/image, and `Alt+Shift+D` to toggle a site — plus one-click download buttons on X/Twitter.
- **Smart queue extras:** pre-queue disk-space fit check, dedup handling, title keyword + whole-word
  blocklists, per-poster blocklist, picture-only-album skipping, and post-download **integrity
  verification** with auto-heal.
- **Optional Telegram push** (Telethon user session) to mirror finished files to a chat.
- Ships as a single **PyInstaller** `--onefile --windowed` exe.

> **Privacy:** this repo is **app source only**. Runtime data (`config.json`, `server_state.json`,
> `cookies.txt`, `telegram.session`, the `downloads/` folder, etc.) is git-ignored and never published.
> Start from `config.example.json`.
