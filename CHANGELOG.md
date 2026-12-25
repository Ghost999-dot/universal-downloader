# Changelog

All notable changes to **Universal Downloader** (the app, the web UI, and the browser userscript).

The userscript version is tracked in its `@version` header; the current release is **1.9.2**.
Dates are `YYYY-MM-DD`.

---

## [Unreleased]

### Telegram push
- A finished download is no longer sent the moment it lands. It waits until it has been tagged
  and checked against your library and everything already sent; only a video that is not a
  copy is uploaded (and then deleted from the PC). Copies stay on the PC and the Telegram pill
  counts them. Videos that couldn't be checked also stay.
- Videos go to Telegram as **albums of up to 10**, one grouped post instead of ten. A short album
  is sent rather than waiting for ten. If an album fails, its videos are sent one at a time so a
  single bad file can't hold back the rest. A video is only deleted after Telegram confirms it.
- Cleared videos stay on the saved list until they are uploaded, so a restart no longer loses
  the ones waiting in the queue.
- **Send the first N library videos** through the same checks (`/api/telegram/send_library`).
- **Held section** in the library (the Telegram pill and a "Held" button next to Duplicates) lists
  every video kept back (copies, couldn't be checked, waiting for a re-check) with a preview,
  size and the reason. Each one can be **sent anyway**, **checked again** or **left here**, one
  at a time or a whole group at once (`/api/telegram/held`, `/api/telegram/held/act`).
- **Several albums upload at once** (`telegram_parallel`, default 4, max 16). On a fast line 8
  uploaded roughly 50% faster than 4 (≈10-12 → ≈16 Mbit/s), but each album then takes longer to
  finish because more are in flight at once.
- **Uploads are about 14x faster** (≈0.9 → ≈12.6 Mbit/s): `cryptg` is now a requirement and is
  bundled into the exe. Without it Telethon encrypts in pure Python and one CPU core is the limit.
- **Downloads pause when the drive is nearly full** (`min_free_gb`, default 20; 0 turns it off)
  and carry on by themselves once space is free. The disk pill shows "downloads paused".

### Erome pages
- **Pages are fetched gzip-compressed**: an Explore page is 34 KB instead of 172 KB, so profile
  scans move less data and answer about twice as fast.

### Faster updates
- The screen refreshes about twice as often: downloads every half second while active,
  scans every second.
- The Duplicates view no longer takes several seconds to load when there are thousands of sets.

### Duplicates
- A **Duplicates** view finds identical files and copies re-saved at another size or quality,
  and shows each set side by side with the copy that stays marked.
- **Delete exact duplicates** or **Delete all not marked KEEP** in one go, or one set at a
  time, through the same type-the-number box. A set can be marked **Not duplicates** and is never offered again.
- Saved clips are never deleted, and nothing is deleted if the copy being kept has gone.
- Every delete made from the app is now logged in `delete_log.jsonl`.

### Feet
- A **Feet (4)** button in the preview marks or unmarks bare feet by hand. It sits on top of the
  dick answer, and your call overrides the detector in the Feet filter. The checker does not
  learn from these yet.
- A **Bare feet shown** filter, and a **Scan for feet** button for videos checked before feet
  were recorded. The scan changes nothing else, and new videos are covered as they are tagged.

### Toys get their own view
- The filter now has **Dildo / toy only**. **Has a dick** holds anything with a real one, and
  **No dick, no toy** holds the rest, so deleting one view cannot take another's clips.
- The delete box now says the checker's guesses are wrong about 1 time in 3, as last measured.

### Delete everything the filters show
- With a filter on (dick yes or no, a creator, a search, or the new **Marked by me**), a button
  deletes every clip it shows, to the Recycle Bin or for good. It lists what is in the batch and
  asks for the number to be typed back. Saved clips are always kept.
- The Recycle Bin is only offered when the whole batch fits in it: Windows destroys what doesn't.
  Deleting a creator folder or a selection now checks this too.
- Only the files that were listed are deleted: one that changed or was saved since is left.
- A post whose every clip was deleted this way is not fetched again by the profile scans.
- A delete can no longer take a whole folder when given a folder name, and a cancelled Recycle
  Bin operation is no longer reported as done.

### Correct the checker while it works
- Click a video in the tagging panel to watch it, or mark it Real, Toy or None under it. The
  panel holds still while you point at it and remembers the last 60.
- **Re-check** button: runs the newest checker over older answers it may change.

### Re-checking old answers
- `python ml/tag_folder.py --recheck` redoes the answers a newer checker may change: clips
  where something had been found, or whose length could not be read. Your own picks are never
  overwritten, and it carries on where it left off if stopped. After the checker has been
  retrained, answers from the earlier version are redone too.

### A second detector for what the first one misses
- When NudeNet finds no male genitalia in any frame, EraX-NSFW gets a look, and needs a find
  in two frames. What it finds still goes to the checker to decide. Optional: it is used when
  its converted model files are in `ml/model/erax/` (small for tagging, medium for learning
  from toy and real picks).
- Picks that gave the checker nothing before can now teach it.
- A long run of picks is saved every 25 clips, so stopping it no longer loses the whole batch.

### A better checker
- The real-or-toy checker now uses the SigLIP image model when its file is in
  `ml/model/siglip/` (CLIP otherwise). On videos it had not learned from it went from 60% to
  70% right.
- Each labelled image is run through the image model once and remembered, so retraining only
  has to look at the new ones.
- Videos with certain characters in their names reported no length, so only their opening
  seconds were checked. They are now sampled across the whole clip.

### An honest accuracy number
- The checker's accuracy is now measured on videos it did not learn from. Images from one
  video look alike, and having them on both sides of the test flattered the score (67% shown,
  60% real on the same labels).

### Tagging shows its work
- **Tag now** opens a live panel: how many new videos are done, how many were flagged, and the
  last 12 tagged with their thumbnails and verdicts. It also picks up a pass that was still
  running when the app restarted.
- Automatic retraining now adds up your picks across runs. Before, one pick could never give
  enough new images to start it.
- A tagging pass no longer rereads every tag file after each 50 clips: it adds the new ones to
  the list, and does a full rebuild only at the first batch and at the end.
- Labelling clips no longer starts an extra status poll each time.

### Switching clips is quick again on large libraries
- The dashboard's per-profile counts took minutes to work out on a 95,000-file library and were
  asked for again every 5 seconds, so the requests piled up and videos waited behind them.
  They now take one fast, shared scan, and the page doesn't ask for them while the Library is open.
- Storyboards stay out of the way: a new one starts once the video is playing, and moving to
  another video stops the last one's build.

### New video player
- The previewer now uses the open-source **Video.js 8.24** with its own skin: opening a clip starts
  it muted, with 10-second skips, speed, picture-in-picture and fullscreen. Space/K play and pause,
  F is fullscreen.
- **Thumbnails over the seek bar**, cut from the clip's storyboard. The storyboard itself is now the
  ▦ Storyboard view (key V) instead of the first thing shown.
- Videos play straight from the original file, so the HLS conversion step and its routes are gone.
  Copies it already made in `ml/hls` are no longer used.
- Deleting the clip that is playing releases the file first, and the server retries a locked delete.
- "Studio" notes below that mention "Play video" now apply to the player itself.

### "Studio" redesign (layout and palette from ChatGPT's preview)
- New flat plum-black and lavender theme on both faces; header brand is now "UNI".
- Library: opening a clip docks a large player on the left with the clip list beside it,
  instead of a full-screen overlay. Closing it returns to the full grid.
- New **Saved** clips: ☆ Save (key S) and an All clips / Saved filter, stored locally in
  `ml/saved.json` (git-ignored). Deleting a clip or folder forgets it.
- Player shortcuts no longer fire while typing in the search box or using a dropdown, and
  leaving the Library closes the open clip.
- Fixed clips with an apostrophe in the name not opening, selecting or deleting.
- The top bar wraps on narrow windows instead of running off the edge.

### Video previewer fixes
- **Storyboards no longer eat gigabytes of RAM.** One preview of a long clip could use over 7 GB;
  frames are now grabbed by small single-threaded ffmpeg processes and it stays around 200 MB.
- **Flicking through clips no longer leaves previews stuck.** Only the newest storyboard is built;
  abandoned ones stop, and "Play video" has its own limit so a storyboard can't block it.
- **No more storyboards of only the first two seconds** when the app was busy.
- **Broken files fail once** instead of being rebuilt over and over.
- Clips with `#` or `'` in their name preview and play again.

### Dashboard and build reliability
- **The dashboard says when its status is stale.** A failed or hung status request now shows a
  "Status may be outdated" pill instead of silently keeping old numbers, and requests no longer overlap.
- **`Build EXE.bat` reports failures.** A failed icon step or PyInstaller run exits non-zero without
  stopping the app; replacing the exe is retried, and the new build is kept if it still can't be.
- **The automated GitHub rebuild bundles `waitress`**, matching the local build.

### Security
- **Cross-site guard now covers every control endpoint.** `/api/jobs/cancel_all`,
  `/api/jobs/retry_failed`, `/api/jobs/<id>/retry` and `/api/folder` reject requests from other
  origins (403), so a random web page can no longer cancel or retry your queue or pop open folders.
  The dashboard, launcher and `/api/download` (userscript bubble) are unaffected.
- **`/api/folder` rejects path traversal.** The `profile` field must be a single folder name; values
  containing `..`, `/`, `\` or `:` now get a 400 instead of resolving outside the downloads folder.
- **Both cross-site guards now fail closed.** A request with no `Origin` header at all used to pass
  both origin checks — the main CSRF guard and a second, separate one in front of the Library ▸ Triage
  endpoints (label/learn/tag/delete/delete-folder/open-in-player) — as if it were same-origin, instead
  of being rejected like a mismatched one. The triage guard in particular fronts an endpoint that
  launches an external video player on an arbitrary local path, so a page that could reach it with no
  `Origin` was more than a data risk. The launcher's own shutdown call now sends an explicit `Origin` so
  it still works.
- **Closed a command-injection path through Mega URLs.** A download request's URL is used, unquoted,
  to build a `cmd /c` command line for the Mega CLI wrapper on Windows; a URL crafted with shell
  metacharacters could break out and run arbitrary commands (the "BatBadBut" class of bug). Mega URLs
  are now checked against a strict whitelist of the characters a real one can contain before they ever
  reach a shell.
- **Fixed an XSS gap in job cards.** A poster name or job id containing a `'` could break out of an
  inline `onclick` handler's string literal; `esc()` HTML-escapes but doesn't escape quotes. Matches the
  escaping already used for the blocklist tags.

### Triage & queue bugfixes
- **A clicked triage card could open the wrong video, or do nothing.** Each card's click handler baked
  in its position in the grid at render time; deleting or teaching (1/2/3 keys) a card removed it from
  the list without re-numbering the rest, so every card after it opened one slot off (or past the end).
  Cards are now looked up by file, not position.
- **A stuck storyboard/HLS load could kill a later, working one.** Reopening the same clip within the
  45s "is it ready yet" window left the first attempt's watchdog armed; if it fired after the second
  attempt had already started playing fine, it tore that one down too and fell back to the slower
  native player for no reason.
- **Retrying a single download could double-run it.** The per-job retry button reset any job straight
  to "queued" regardless of its current status, so clicking it (or a stale click) while a job was still
  `downloading` could get the same job claimed by a second worker thread. It now only re-stages a job
  that's actually in `error`.
- **A storyboard request could spawn an ffmpeg process even on a cache hit.** Probing a clip's duration
  to pick the sprite-sheet grid ran before the cache check, so a repeat request for an already-generated
  sheet still used an uncapped `ffmpeg -i` call — the same failure mode the concurrency cap was added to
  prevent. Duration is now cached per file and the probe itself is capped alongside sheet/HLS generation.
- **"Not taught by me" was hiding almost everything.** The filter checked the raw per-class tag dict
  that every auto-tagged clip gets, not whether a person had actually reviewed it, so it hid nearly the
  whole library instead of just what you'd already taught.
- **Smaller fixes:** the retry counter no longer silently resets on app restart (a clip that had
  exhausted its retries would quietly get a fresh budget); re-submitting a permanently blocked or
  dead URL no longer reports it as "already downloading"; the tag index's read-modify-write is now
  locked and written atomically (two tags landing close together could previously overwrite each
  other, or truncate the whole index on a crash mid-write); the "with a dick" count on the library
  summary no longer includes files that were deleted outside the app; clicking the Library tab again
  while it's already open no longer starts a second background status-poll loop; and unchecking
  "Audio only" now actually puts the format back to video instead of leaving it stuck on MP3.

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
