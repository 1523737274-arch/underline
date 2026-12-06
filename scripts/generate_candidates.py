"""
Regex co-occurrence candidate generator (debug / fallback).
Demo judgments use curated data/candidates.json — do not treat this output as gold.
"""
from __future__ import annotations

import json
from itertools import combinations
from pathlib import Path

from snapshot_util import DATA_DIR, load_json


def main() -> None:
    # Prefer curated entities; else regex sidecar
    curated = DATA_DIR / "entities.json"
    sidecar = DATA_DIR / "snapshot_with_entities.json"
    if curated.exists():
        data = load_json(curated)
        print(f"读取 curated {curated.name}")
    elif sidecar.exists():
        data = load_json(sidecar)
        print(f"读取 {sidecar.name}")
    else:
        raise SystemExit("请先准备 entities.json 或运行 extract_entities.py")

    items = data.get("items") or []
    # Normalize entity names whether dicts or strings
    norm_items = []
    for it in items:
        ents = []
        for e in it.get("entities") or []:
            if isinstance(e, dict):
                if e.get("name"):
                    ents.append(e["name"])
            else:
                ents.append(str(e))
        row = dict(it)
        row["_ent_names"] = set(ents)
        norm_items.append(row)

    candidates = []
    for a, b in combinations(norm_items, 2):
        common = sorted(a["_ent_names"] & b["_ent_names"])
        if len(common) >= 1:
            candidates.append(
                {
                    "id_a": str(a.get("id")),
                    "id_b": str(b.get("id")),
                    "title_a": a.get("title"),
                    "title_b": b.get("title"),
                    "url_a": a.get("url"),
                    "url_b": b.get("url"),
                    "common_entities": common,
                    "score": len(common),
                }
            )
    candidates.sort(key=lambda x: x["score"], reverse=True)

    out = DATA_DIR / "candidates_regex.json"
    payload = {
        "note": "regex fallback only; Demo uses curated candidates.json",
        "pair_count": len(candidates),
        "pairs": candidates,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"生成 {len(candidates)} 个正则候选对 → {out}（未覆盖 curated candidates.json）")
    for c in candidates[:8]:
        print(f"  {c['common_entities']} | {c['title_a'][:28]} ↔ {c['title_b'][:28]}")


if __name__ == "__main__":
    main()
