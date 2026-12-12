"""Assemble ml/tags_index.json from every `<file>.tags.json` sidecar under
downloads/videos. The app's Library/Triage face reads this for fast listing.
"""
from __future__ import annotations
import json
import os
import time

import paths


def build() -> dict:
    index = {}
    for root, _dirs, files in os.walk(paths.DOWNLOADS):
        for name in files:
            if not name.endswith(".tags.json"):
                continue
            side = os.path.join(root, name)
            try:
                with open(side, encoding="utf-8") as f:
                    tag = json.load(f)
            except Exception:
                continue
            rel = tag.get("rel")
            if not rel:
                continue
            index[rel] = {
                "rel": rel,
                "creator": rel.split("/")[0] if "/" in rel else "",
                "kind": tag.get("kind"),
                "size": tag.get("size", 0),
                "mtime": tag.get("mtime", 0),
                "duration": tag.get("duration", 0),
                "dick": tag.get("dick", {}),
                "dildo": tag.get("dildo", {}),
                "labels": tag.get("labels", {}),
                "model": tag.get("model"),
                "tagged_at": tag.get("tagged_at", 0),
            }
    out = {"built_at": int(time.time()), "count": len(index), "items": index}
    paths.save_json(paths.TAGS_INDEX, out)
    return out


if __name__ == "__main__":
    o = build()
    print(f"index built: {o['count']} tagged files -> {paths.TAGS_INDEX}")
