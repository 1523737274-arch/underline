"""Build graph.json: all hot items as nodes; judged non-none pairs as edges."""
from __future__ import annotations

import json
from pathlib import Path

from snapshot_util import DATA_DIR, load_entities, load_json


def main() -> None:
    entities = load_entities()
    judgments_path = DATA_DIR / "judgments.json"
    if not judgments_path.exists():
        raise SystemExit("请先运行 judge_evidence.py，生成 data/judgments.json")

    payload = load_json(judgments_path)
    judgments = payload.get("judgments") if isinstance(payload, dict) else payload

    nodes = []
    for it in entities.get("items", []):
        ent_names = []
        for e in it.get("entities") or []:
            if isinstance(e, dict):
                name = e.get("name")
                if name:
                    ent_names.append(name)
            elif isinstance(e, str):
                ent_names.append(e)
        nodes.append(
            {
                "id": str(it["id"]),
                "rank": it.get("rank"),
                "title": it.get("title") or "",
                "url": it.get("url") or "",
                "summary": it.get("summary") or "",
                "domains": it.get("domains") or [],
                "entities": ent_names[:12],
            }
        )

    edges = []
    for j in judgments or []:
        judgment = j.get("judgment") or {}
        relation = judgment.get("relation")
        if not relation or relation == "none":
            continue
        edges.append(
            {
                "from": str(j["id_a"]),
                "to": str(j["id_b"]),
                "relation": relation,
                "confidence": judgment.get("confidence") or "speculative",
                "rationale": judgment.get("rationale") or "",
                "evidence": judgment.get("evidence_quotes") or [],
                "evidence_note": judgment.get("evidence_note")
                or "已用搜索补证；详见各边 evidence_note",
                "is_golden_sample": bool(j.get("is_golden_sample")),
                "cross_domain": j.get("cross_domain"),
            }
        )

    graph = {
        "snapshot_at": entities.get("snapshot_at") or payload.get("snapshot_at"),
        "generated_from": "entities.json + judgments.json",
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
        "ui_hints": {
            "fold_confidence": ["speculative"],
            "evidence_label": "已用知乎搜索/全网搜索补证；请查看各条 evidence_note",
        },
    }

    out = DATA_DIR / "graph.json"
    out.write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"图已生成：{len(nodes)} 节点，{len(edges)} 边 → {out}")
    for e in edges:
        print(f"  [{e['confidence']}/{e['relation']}] {e['from']} ↔ {e['to']}")


if __name__ == "__main__":
    main()
