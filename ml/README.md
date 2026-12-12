# UNI — Face 2 (Library / Triage) ML pipeline

This folder is the engine behind the app's **Library** face: it checks videos for
an **actual dick** so you can pick what to delete, fast. It lives in its own venv
(`.venv`, Python 3.14) so the app's `.exe` stays slim — the app just reads the JSON
this produces and serves the media.

## The two faces of UNI
1. **Downloader** — grab a whole page at highest quality into a titled folder (unchanged).
2. **Library / Triage** — browse `downloads/videos`, see each clip's dick check,
   preview instantly (no Explorer wait), delete to the Recycle Bin in one click.

## How the check works
- **NudeNet** (local ONNX) finds exposed genitalia and gives a presence read. On its
  own it can't tell a real penis from a dildo — both read as "male genitalia".
- The **trained head** (CLIP image embeddings → scikit-learn) is what separates
  **dick vs dildo vs neither**. It only exists after you label some crops.

## Everyday use (no training needed)
From the app's Library face, click **⚙ Tag now** — or run a full pass here:
```
.venv\Scripts\python.exe tag_folder.py --workers 4 --frames 5
```
Each video gets a `<file>.tags.json` sidecar; `tags_index.json` is the combined index
the app reads. Re-running only tags new/untagged files. `--watch` keeps tagging as new
downloads land.

## Train the dick-vs-dildo model (one-time, then re-train anytime)
1. **Harvest candidate crops** from your library (unlabelled samples):
   ```
   .venv\Scripts\python.exe extract_crops.py --max-videos 1500 --frames 10
   ```
2. **Label them fast** (keyboard 1=dick 2=dildo 3=neither, space=skip, u=undo):
   ```
   .venv\Scripts\python.exe review.py      ->  http://127.0.0.1:9899
   ```
   Aim for ~150+ of each class for a decent model; more = better.
3. **Train** (or click "Train now" in the labeller):
   ```
   .venv\Scripts\python.exe train.py
   ```
   Writes `model/dick_vs_dildo.joblib` + `model/metrics.json` (CV accuracy, confusion).
4. Re-tag so the trained head is applied:
   ```
   .venv\Scripts\python.exe tag_folder.py --frames 5
   ```
   (sidecars are rebuilt with a real dick/dildo score instead of presence-only.)

## Files
| file | role |
|------|------|
| `paths.py` | shared paths + ffmpeg frame sampling |
| `detect.py` | NudeNet wrapper (presence + genitalia crops) |
| `embed.py` | CLIP ViT-B/32 vision encoder (ONNX) → 512-d embedding |
| `extract_crops.py` | harvest candidate crops to label |
| `review.py` | keyboard labelling UI (port 9899) |
| `train.py` | train the sklearn head on CLIP embeddings |
| `tagger.py` | tag one file → sidecar |
| `tag_folder.py` | batch/`--watch` tagger (parallel) |
| `build_index.py` | assemble `tags_index.json` from sidecars |
| `fetch_clip.py` | (re)download the CLIP vision ONNX |
| `model/clip_vision.onnx` | CLIP vision encoder (~352 MB) |

Nothing here is bundled into the exe; deleting `.venv` just disables Face 2's tagging
(the app shows "ML tools not installed"). Media and sidecars are never uploaded anywhere.
