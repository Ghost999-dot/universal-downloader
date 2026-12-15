"""Assemble ml/tags_index.json from every `<file>.tags.json` sidecar under
downloads/videos. The app's Library/Triage face reads this for fast listing.
"""
from __future__ import annotations
import json
import os
import time

import paths


def _entry(side: str):
    """(rel, index entry) for one sidecar, or None if it is missing or unreadable."""
    try:
        with open(side, encoding="utf-8") as f:
            tag = json.load(f)
    except Exception:
        return None
    rel = tag.get("rel")
    if not rel:
        return None
    return rel, {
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


def build() -> dict:
    """Rebuild from every sidecar. Slow on a big library: it opens one file per clip."""
    index = {}
    for root, _dirs, files in os.walk(paths.DOWNLOADS):
        for name in files:
            if name.endswith(".tags.json"):
                found = _entry(os.path.join(root, name))
                if found:
                    index[found[0]] = found[1]
    out = {"built_at": int(time.time()), "count": len(index), "items": index}
    paths.save_json(paths.TAGS_INDEX, out)
    return out


def update(videos) -> dict:
    """Add just these clips to the existing index. A clip whose sidecar has gone (deleted
    since it was tagged) is left out. With no usable index, rebuilds instead."""
    out = paths.load_json(paths.TAGS_INDEX, None)
    if not isinstance(out, dict) or not isinstance(out.get("items"), dict):
        return build()
    for video in videos:
        found = _entry(str(video) + ".tags.json")
        if found:
            out["items"][found[0]] = found[1]
    out["count"] = len(out["items"])
    paths.save_json(paths.TAGS_INDEX, out)
    return out


if __name__ == "__main__":
    o = build()
    print(f"index built: {o['count']} tagged files -> {paths.TAGS_INDEX}")
