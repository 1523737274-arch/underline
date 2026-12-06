"""Shared helpers for reading the real zhihu-cli hot snapshot wrapper."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def question_id_from_url(url: str) -> str:
    m = re.search(r"/question/(\d+)", url or "")
    return m.group(1) if m else (url or "")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_hot_items(snap: dict) -> list[dict]:
    """Accept real CLI wrapper OR a flat {items:[...]} / sample shape."""
    items = []
    if isinstance(snap.get("result"), dict):
        raw = (snap["result"].get("Data") or {}).get("Items") or []
        for i, it in enumerate(raw, start=1):
            url = it.get("Url") or it.get("url") or ""
            items.append(
                {
                    "id": question_id_from_url(url),
                    "rank": i,
                    "title": it.get("Title") or it.get("title") or "",
                    "url": url.split("?")[0] if url else "",
                    "summary": it.get("Summary") or it.get("summary") or "",
                    "thumbnail": it.get("ThumbnailUrl") or it.get("thumbnail") or "",
                }
            )
        return items

    raw = snap.get("items") or snap.get("Items") or []
    for i, it in enumerate(raw, start=1):
        url = it.get("url") or it.get("Url") or ""
        items.append(
            {
                "id": it.get("id") or question_id_from_url(url),
                "rank": it.get("rank") or i,
                "title": it.get("title") or it.get("Title") or "",
                "url": (url.split("?")[0] if url else ""),
                "summary": it.get("summary") or it.get("Summary") or "",
                "thumbnail": it.get("thumbnail") or it.get("ThumbnailUrl") or "",
            }
        )
    return items


def load_snapshot(path: Path | None = None) -> tuple[dict, list[dict]]:
    path = path or (DATA_DIR / "snapshot.json")
    if not path.exists():
        path = DATA_DIR / "sample_snapshot.json"
    snap = load_json(path)
    return snap, normalize_hot_items(snap)


def load_entities(path: Path | None = None) -> dict:
    """Prefer curated entities.json (gold). Fall back to regenerating from snapshot."""
    path = path or (DATA_DIR / "entities.json")
    if path.exists():
        return load_json(path)
    snap, items = load_snapshot()
    return {
        "snapshot_at": snap.get("snapshot_at"),
        "source": "normalized_from_snapshot_only",
        "item_count": len(items),
        "items": items,
    }


def load_candidates(path: Path | None = None) -> dict | list:
    path = path or (DATA_DIR / "candidates.json")
    if not path.exists():
        raise FileNotFoundError(f"missing {path}; copy curated candidates or run generate_candidates.py")
    return load_json(path)


def candidate_pairs(data: dict | list) -> list[dict]:
    if isinstance(data, dict):
        return list(data.get("pairs") or [])
    return list(data)
