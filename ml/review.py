"""Fast keyboard labelling UI for the extracted crops.

  python review.py           # http://127.0.0.1:9899
Keys:  1 = dick   2 = dildo   3 = neither   space = skip   u = undo
Writes dataset/labels.csv. Click "Train now" (or run train.py) when you have a
few dozen of each.
"""
from __future__ import annotations
import csv
import io
import subprocess
import sys

from flask import Flask, jsonify, request, send_file, Response

import paths

app = Flask(__name__)

_labels: dict[str, str] = {}      # crop -> label
_order: list[str] = []            # crops awaiting a label, in serve order
_history: list[str] = []          # crops labelled this session (for undo)


def _load_labels():
    _labels.clear()
    if paths.LABELS_CSV.exists():
        with paths.LABELS_CSV.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                c = (r.get("crop") or "").strip()
                l = (r.get("label") or "").strip().lower()
                if c and l:
                    _labels[c] = l


def _write_labels():
    tmp = paths.LABELS_CSV.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["crop", "label"])
        for c, l in _labels.items():
            w.writerow([c, l])
    import os
    os.replace(tmp, paths.LABELS_CSV)


def _refresh_order():
    _order.clear()
    allc = sorted(p.name for p in paths.CROPS_DIR.glob("*.jpg"))
    for name in allc:
        if name not in _labels:
            _order.append(name)


_load_labels()
_refresh_order()

PAGE = """<!doctype html><html><head><meta charset=utf-8>
<title>Crop Labeller</title><style>
 :root{--bg:#1a1022;--fg:#eee;--accent:#b06bff}
 body{background:var(--bg);color:var(--fg);font-family:system-ui,sans-serif;margin:0;
   display:flex;flex-direction:column;align-items:center;min-height:100vh}
 h1{font-size:16px;font-weight:600;margin:12px;color:var(--accent)}
 #img{max-width:min(90vw,520px);max-height:62vh;border:2px solid #333;border-radius:8px;background:#000}
 .row{display:flex;gap:10px;margin:14px;flex-wrap:wrap;justify-content:center}
 button{font-size:15px;padding:12px 18px;border-radius:8px;border:0;cursor:pointer;font-weight:600}
 .dick{background:#2e7d32;color:#fff}.dildo{background:#b71c1c;color:#fff}
 .neither{background:#555;color:#fff}.skip{background:#333;color:#aaa}.undo{background:#444;color:#ccc}
 .train{background:var(--accent);color:#fff}
 #stat{font-size:13px;color:#aaa;margin:4px}
 kbd{background:#000;border:1px solid #555;border-radius:4px;padding:1px 6px;font-size:12px}
 #out{white-space:pre-wrap;font-family:monospace;font-size:12px;color:#9f9;max-width:90vw}
</style></head><body>
<h1>Crop Labeller — is this an actual dick?</h1>
<div id=stat>loading…</div>
<img id=img>
<div class=row>
 <button class=dick onclick="lab('dick')"><kbd>1</kbd> Dick</button>
 <button class=dildo onclick="lab('dildo')"><kbd>2</kbd> Dildo</button>
 <button class=neither onclick="lab('neither')"><kbd>3</kbd> Neither</button>
 <button class=skip onclick="next()"><kbd>space</kbd> Skip</button>
 <button class=undo onclick="undo()"><kbd>u</kbd> Undo</button>
</div>
<div class=row><button class=train onclick="train()">Train now</button></div>
<div id=out></div>
<script>
let cur=null;
async function load(){const r=await fetch('/api/next');const j=await r.json();cur=j.crop;
 document.getElementById('img').src = cur? ('/crop/'+encodeURIComponent(cur)+'?t='+Date.now()) : '';
 document.getElementById('stat').textContent =
   `labelled: dick ${j.counts.dick||0} · dildo ${j.counts.dildo||0} · neither ${j.counts.neither||0}  |  remaining ${j.remaining}`;
 if(!cur) document.getElementById('stat').textContent += '  — all crops labelled 🎉';}
async function lab(l){if(!cur)return;await fetch('/api/label',{method:'POST',headers:{'content-type':'application/json'},
   body:JSON.stringify({crop:cur,label:l})});load();}
function next(){load();}
async function undo(){await fetch('/api/undo',{method:'POST'});load();}
async function train(){document.getElementById('out').textContent='training…';
   const r=await fetch('/api/train',{method:'POST'});const j=await r.json();
   document.getElementById('out').textContent=j.output;}
document.addEventListener('keydown',e=>{
   if(e.key==='1')lab('dick');else if(e.key==='2')lab('dildo');
   else if(e.key==='3')lab('neither');else if(e.key===' '){e.preventDefault();next();}
   else if(e.key==='u')undo();});
load();
</script></body></html>"""


@app.route("/")
def index():
    return Response(PAGE, mimetype="text/html")


@app.route("/api/next")
def api_next():
    from collections import Counter
    counts = Counter(_labels.values())
    crop = _order[0] if _order else None
    return jsonify({"crop": crop, "remaining": len(_order), "counts": dict(counts)})


@app.route("/crop/<path:name>")
def crop(name):
    p = paths.CROPS_DIR / name
    if not p.exists():
        return ("missing", 404)
    return send_file(str(p), mimetype="image/jpeg")


@app.route("/api/label", methods=["POST"])
def api_label():
    data = request.get_json(force=True)
    crop = data.get("crop"); label = (data.get("label") or "").lower()
    if crop and label in ("dick", "dildo", "neither"):
        _labels[crop] = label
        if crop in _order:
            _order.remove(crop)
        _history.append(crop)
        _write_labels()
    return jsonify({"ok": True})


@app.route("/api/undo", methods=["POST"])
def api_undo():
    if _history:
        crop = _history.pop()
        _labels.pop(crop, None)
        if crop not in _order:
            _order.insert(0, crop)
        _write_labels()
    return jsonify({"ok": True})


@app.route("/api/train", methods=["POST"])
def api_train():
    try:
        out = subprocess.run([sys.executable, str(paths.ML_DIR / "train.py")],
                             capture_output=True, text=True, timeout=1800)
        return jsonify({"output": (out.stdout + "\n" + out.stderr)[-4000:]})
    except Exception as e:
        return jsonify({"output": f"error: {e}"})


if __name__ == "__main__":
    print("Crop labeller -> http://127.0.0.1:9899")
    app.run(host="127.0.0.1", port=9899, threaded=True)
