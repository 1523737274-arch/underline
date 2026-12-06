"""
Lightweight entity extract from the real CLI snapshot wrapper.
Prefer curated data/entities.json as the pipeline source of truth;
this script remains runnable for regeneration / debugging.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from snapshot_util import DATA_DIR, load_snapshot


def extract_entities(title: str, summary: str = "") -> list[str]:
    text = f"{title} {summary}"
    entities: set[str] = set()
    entities.update(re.findall(r"\b[A-Z][a-zA-Z0-9\-]{1,20}\b", text))
    patterns = [
        r"[\u4e00-\u9fa5]{2,8}(?:公司|集团|科技|银行|大学|实验室)",
        r"(比特币|以太坊|ChatGPT|DeepSeek|谷歌|Google|腾讯|OpenAI|特斯拉|苹果|微软|英伟达|黄仁勋|特朗普|Mozilla|Chrome)",
        r"(P-256|CA证书|红曲|闲鱼|高铁|商务座|庞加莱)",
    ]
    for p in patterns:
        entities.update(re.findall(p, text))
    return sorted(entities)


def main() -> None:
    snap, items = load_snapshot()
    enriched = []
    for item in items:
        row = dict(item)
        row["entities"] = extract_entities(item["title"], item["summary"])
        enriched.append(row)

    out = {
        "snapshot_at": snap.get("snapshot_at"),
        "source": "regex_extract_from_snapshot; prefer curated entities.json for Demo",
        "item_count": len(enriched),
        "items": enriched,
    }
    # Write sidecar so we do not overwrite curated entities.json by accident
    path = DATA_DIR / "snapshot_with_entities.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已处理 {len(enriched)} 条 → {path}")
    print("注意：正式判定/构图请使用 curated data/entities.json，不要用本正则结果覆盖。")
    for item in enriched[:8]:
        print(f"[{item['rank']}] {item['title'][:46]} → {item['entities']}")


if __name__ == "__main__":
    main()
