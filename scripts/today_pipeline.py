"""Today-hot pipeline: pull (or fixture) → entities → candidates → judge → graph.

Writes ONLY under a today output directory and optional graph_data_today.js.
NEVER overwrites contest snapshot / judgments / web/graph_data.js.
External search is OFF by default (UNDERLINE_TODAY_SEARCH=1 to enable, capped).
Live hot pull only when source=live (requires zhihu-cli).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from itertools import combinations
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from snapshot_util import normalize_hot_items, question_id_from_url  # noqa: E402
from extract_entities import extract_entities  # noqa: E402
import cli_runner  # noqa: E402

BJ = timezone(timedelta(hours=8))

DOMAIN_RULES: list[tuple[str, list[str]]] = [
    ("ai", ["AI", "人工智能", "大模型", "DeepSeek", "OpenAI", "ChatGPT", "模型", "算力", "GPU"]),
    ("crypto", ["比特币", "以太坊", "加密货币", "区块链", "BTC"]),
    ("security", ["P-256", "证书", "密码", "量子", "漏洞", "攻击", "安全"]),
    ("tech", ["谷歌", "Google", "腾讯", "微软", "苹果", "Chrome", "浏览器", "科技"]),
    ("finance", ["跌破", "股市", "美元", "港股", "美联储", "利率", "爆仓"]),
    ("politics", ["特朗普", "参议院", "白宫", "国会", "法案", "政府"]),
    ("energy", ["核电", "核电站", "电力", "电费", "能源", "数据中心"]),
    ("health", ["制药", "肾", "保健品", "医院", "病例", "药物"]),
    ("legal", ["维权", "赔偿", "起诉", "法规", "合规"]),
    ("society", ["致歉", "员工", "消费者", "社会"]),
    ("math", ["庞加莱", "猜想", "拓扑", "数学"]),
]

# Soft theme buckets used only for candidate generation (not evidence).
THEME_MARKERS: list[tuple[str, list[str]]] = [
    ("crypto_security_shock", ["P-256", "密码", "量子", "比特币", "加密货币", "后量子"]),
    ("ai_model_governance", ["开源", "额度", "外部模型", "DeepSeek", "安全缓冲", "Token"]),
    ("ai_math_breakthrough", ["AI", "庞加莱", "猜想", "密码分析", "突破"]),
    ("us_ai_infra_politics", ["特朗普", "黄仁勋", "数据中心", "参议院", "核电", "英伟达"]),
]


def now_bj_iso() -> str:
    return datetime.now(BJ).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def infer_domains(title: str, summary: str) -> list[str]:
    text = f"{title} {summary}"
    found: list[str] = []
    for dom, kws in DOMAIN_RULES:
        if any(k in text for k in kws):
            found.append(dom)
    return found or ["general"]


def theme_tags(title: str, summary: str) -> set[str]:
    text = f"{title} {summary}"
    tags = set()
    for name, kws in THEME_MARKERS:
        hits = sum(1 for k in kws if k in text)
        if hits >= 2:
            tags.add(name)
    return tags


def wrap_live_hot(cli_result: dict, quota_before: Any = None) -> dict:
    return {
        "snapshot_at": now_bj_iso(),
        "source": "zhihu-cli hot --limit 30",
        "quota_before": quota_before,
        "result": cli_result if "Data" in (cli_result or {}) else {"Data": cli_result},
    }


def ensure_snapshot_shape(raw: dict, *, source_label: str) -> dict:
    """Accept CLI wrapper or flat items; always return wrapper-ish dict."""
    if isinstance(raw.get("result"), dict):
        out = dict(raw)
        out.setdefault("snapshot_at", now_bj_iso())
        out["source"] = source_label
        return out
    items = raw.get("items") or raw.get("Items") or []
    # Convert flat → CLI-like Items
    cli_items = []
    for it in items:
        cli_items.append(
            {
                "Title": it.get("title") or it.get("Title") or "",
                "Url": it.get("url") or it.get("Url") or "",
                "Summary": it.get("summary") or it.get("Summary") or "",
                "ThumbnailUrl": it.get("thumbnail") or it.get("ThumbnailUrl") or "",
            }
        )
    return {
        "snapshot_at": raw.get("snapshot_at") or now_bj_iso(),
        "source": source_label,
        "result": {"Data": {"Items": cli_items}},
        "fixture_note": raw.get("fixture_note"),
    }


def build_entities(snap: dict, items: list[dict]) -> dict:
    enriched = []
    for item in items:
        ents = extract_entities(item["title"], item["summary"])
        domains = infer_domains(item["title"], item["summary"])
        enriched.append(
            {
                "id": str(item["id"]),
                "rank": item.get("rank"),
                "title": item.get("title") or "",
                "url": item.get("url") or "",
                "summary": item.get("summary") or "",
                "entities": [{"type": "auto", "name": e} for e in ents],
                "domains": domains,
                "theme_tags": sorted(theme_tags(item["title"], item["summary"])),
            }
        )
    return {
        "snapshot_at": snap.get("snapshot_at"),
        "generated_at": now_bj_iso(),
        "source": "today_pipeline:regex_extract+domain_rules",
        "item_count": len(enriched),
        "items": enriched,
    }


def _ent_names(item: dict) -> set[str]:
    names = set()
    for e in item.get("entities") or []:
        if isinstance(e, dict) and e.get("name"):
            names.add(str(e["name"]))
        elif isinstance(e, str):
            names.add(e)
    return names


def generate_candidates(entities: dict, *, max_pairs: int = 8) -> dict:
    items = entities.get("items") or []
    scored: list[dict] = []
    for a, b in combinations(items, 2):
        ea, eb = _ent_names(a), _ent_names(b)
        common = sorted(ea & eb)
        themes = set(a.get("theme_tags") or []) & set(b.get("theme_tags") or [])
        dom_a = set(a.get("domains") or [])
        dom_b = set(b.get("domains") or [])
        cross = bool(dom_a and dom_b and dom_a != dom_b and not dom_a.issubset(dom_b) and not dom_b.issubset(dom_a))
        # also treat disjoint primary domains as cross when intersection small
        if dom_a and dom_b and len(dom_a & dom_b) == 0:
            cross = True
        score = len(common) * 3 + len(themes) * 4
        # weak title token overlap (Chinese 2+ / Latin 3+)
        ta = set(re.findall(r"[\u4e00-\u9fa5]{2,8}|[A-Za-z][A-Za-z0-9\-]{2,20}", a.get("title") or ""))
        tb = set(re.findall(r"[\u4e00-\u9fa5]{2,8}|[A-Za-z][A-Za-z0-9\-]{2,20}", b.get("title") or ""))
        # drop ultra-common tokens
        stop = {"如何", "怎么", "怎样", "是否", "为什么", "什么", "还是", "一个", "我们", "他们", "可以", "没有"}
        tok_common = sorted((ta & tb) - stop)
        score += min(len(tok_common), 3)

        if score < 3 and not themes and len(common) < 1:
            continue
        if not common and not themes and len(tok_common) < 2:
            continue

        if themes and cross:
            hyp = "same_underlying_event"
        elif common or themes:
            hyp = "related_topic"
        else:
            hyp = "related_topic"

        scored.append(
            {
                "id_a": str(a["id"]),
                "id_b": str(b["id"]),
                "title_a": a.get("title"),
                "title_b": b.get("title"),
                "url_a": a.get("url"),
                "url_b": b.get("url"),
                "shared_entities": common or tok_common[:4],
                "common_themes": sorted(themes),
                "domains": sorted(dom_a | dom_b),
                "cross_domain": cross,
                "relation_hypothesis": hyp,
                "why_candidate": (
                    f"自动候选：共享实体 {common or '无'}；主题标记 {sorted(themes) or '无'}；"
                    f"标题词重叠 {tok_common[:4] or '无'}。仅供后续取证，非已证实。"
                ),
                "score": score,
                "is_golden_sample": False,
            }
        )
    scored.sort(key=lambda x: x["score"], reverse=True)
    pairs = scored[:max_pairs]
    return {
        "generated_at": now_bj_iso(),
        "snapshot_at": entities.get("snapshot_at"),
        "method": "today_pipeline:entity_cooccurrence+theme_markers; capped",
        "item_count": len(items),
        "pair_count": len(pairs),
        "pairs": pairs,
        "rejected_examples": [],
    }


def _quote(text: str, max_len: int = 160) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= max_len else t[: max_len - 1] + "…"


def judge_offline(pairs: list[dict], by_id: dict[str, dict]) -> list[dict]:
    results = []
    for pair in pairs:
        a = by_id.get(str(pair["id_a"]), {})
        b = by_id.get(str(pair["id_b"]), {})
        title_a = a.get("title") or pair.get("title_a") or ""
        title_b = b.get("title") or pair.get("title_b") or ""
        sum_a = a.get("summary") or ""
        sum_b = b.get("summary") or ""
        hyp = pair.get("relation_hypothesis") or "related_topic"
        relation = "same_underlying_event" if hyp == "same_underlying_event" else "related_topic"
        rationale = (
            "离线假设（尚未外部取证）：仅依据实体/主题共现与条目标题摘要。"
            "两侧热榜正文不算独立外部来源，故 confidence=speculative，不得标为 corroborated。"
        )
        evidence_quotes = [
            _quote(title_a),
            _quote(sum_a or title_a),
            _quote(title_b),
            _quote(sum_b or title_b),
        ]
        seen = set()
        clean = []
        for q in evidence_quotes:
            if q and q not in seen:
                seen.add(q)
                clean.append(q)
        results.append(
            {
                "id_a": str(pair["id_a"]),
                "id_b": str(pair["id_b"]),
                "title_a": title_a,
                "title_b": title_b,
                "url_a": a.get("url") or pair.get("url_a"),
                "url_b": b.get("url") or pair.get("url_b"),
                "is_golden_sample": bool(pair.get("is_golden_sample")),
                "cross_domain": pair.get("cross_domain"),
                "shared_entities": pair.get("shared_entities"),
                "judgment": {
                    "relation": relation,
                    "confidence": "speculative",
                    "rationale": rationale,
                    "evidence_quotes": clean,
                    "evidence_source": "snapshot_title_summary_only",
                    "evidence_note": "来自条目标题/摘要，尚未外部取证；两侧热榜正文不算独立外部来源，故不得标为 corroborated。",
                },
            }
        )
    # Hard safety
    for r in results:
        if r["judgment"]["confidence"] == "corroborated":
            raise RuntimeError("refusing to write fabricated corroborated judgment")
    return results


def _search_hits_text(payload: dict) -> list[tuple[str, str, str]]:
    """Return list of (title, url, snippet) from zhihu/global search JSON without assuming one shape."""
    rows: list[tuple[str, str, str]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            # Common item shapes
            title = node.get("Title") or node.get("title")
            url = node.get("Url") or node.get("url") or node.get("Link") or ""
            snippet = (
                node.get("ContentText")
                or node.get("Summary")
                or node.get("snippet")
                or node.get("content")
                or ""
            )
            if title and (url or snippet):
                rows.append((str(title), str(url), str(snippet)[:240]))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for it in node:
                walk(it)

    walk(payload)
    # de-dupe by url/title
    seen = set()
    out = []
    for t, u, s in rows:
        key = u or t
        if key in seen:
            continue
        seen.add(key)
        out.append((t, u, s))
    return out[:8]


def maybe_enrich_with_search(
    judgments: list[dict],
    *,
    enabled: bool,
    max_total_searches: int,
    receipt_dir: Path,
) -> tuple[list[dict], dict]:
    """Optional external search. Default off. Never auto-mark corroborated."""
    meta = {
        "enabled": enabled,
        "searches_used": 0,
        "cap": max_total_searches,
        "note": "search disabled" if not enabled else "search enabled with cap",
    }
    if not enabled:
        return judgments, meta

    receipt_dir.mkdir(parents=True, exist_ok=True)
    used = 0
    for idx, row in enumerate(judgments):
        if used >= max_total_searches:
            meta["note"] = f"reached search cap {max_total_searches}; remaining pairs stay speculative"
            break
        title_a = row.get("title_a") or ""
        title_b = row.get("title_b") or ""
        # Build conservative queries from short titles
        q_link = f"{title_a[:18]} {title_b[:18]}"
        queries = [
            ("global", q_link[:80]),
            ("zhihu", q_link[:80]),
        ]
        collected: list[tuple[str, str, str, str]] = []  # source, title, url, snippet
        searches_used = []
        for kind, q in queries:
            if used >= max_total_searches:
                break
            try:
                if kind == "global":
                    payload = cli_runner.search_global(q, count=5)
                else:
                    payload = cli_runner.search_zhihu(q, count=5)
                used += 1
                searches_used.append(f"search {kind} --query {q!r}")
                safe_name = f"pair{idx}_{kind}_{used}.json"
                write_json(receipt_dir / safe_name, {"query": q, "kind": kind, "payload": payload})
                for t, u, s in _search_hits_text(payload):
                    collected.append((kind, t, u, s))
            except cli_runner.CliError as exc:
                # Fail soft per query; keep speculative
                write_json(
                    receipt_dir / f"pair{idx}_{kind}_error_{used}.json",
                    {"query": q, "error": exc.as_dict()},
                )
                used += 1  # count attempted against cap to avoid tight loops
                searches_used.append(f"search {kind} FAILED")

        # Upgrade policy: only consistent if ≥2 independent external hits that
        # jointly mention distinctive tokens from BOTH sides. Never corroborated here.
        tokens_a = set(re.findall(r"[\u4e00-\u9fa5]{2,8}|[A-Za-z][A-Za-z0-9\-]{2,}", title_a))
        tokens_b = set(re.findall(r"[\u4e00-\u9fa5]{2,8}|[A-Za-z][A-Za-z0-9\-]{2,}", title_b))
        stop = {"如何", "怎么", "怎样", "是否", "为什么", "什么", "还是", "一个"}
        tokens_a -= stop
        tokens_b -= stop

        supporting = []
        domains_seen = set()
        for kind, t, u, s in collected:
            text = f"{t} {s}"
            hit_a = any(tok in text for tok in list(tokens_a)[:8])
            hit_b = any(tok in text for tok in list(tokens_b)[:8])
            if hit_a and hit_b:
                host = re.sub(r"^https?://([^/]+).*$", r"\1", u) if u else kind
                supporting.append((host, kind, t, u, s))
                domains_seen.add(host or kind)

        j = row["judgment"]
        if len(domains_seen) >= 2 and len(supporting) >= 2:
            j["confidence"] = "consistent"
            j["evidence_source"] = "zhihu-cli search (capped); auto-consistent only"
            j["evidence_note"] = (
                "已用搜索补证：至少两个不同来源同时触及两侧要素，升为 consistent；"
                "自动流程不会标 corroborated（需人工确认独立来源实质支撑同一判定）。"
            )
            j["rationale"] = (
                "外部搜索后多源同时覆盖两侧标题要素，叙述方向一致，但仍不足以自动坐实同一底层事件，"
                "故为 consistent 而非 corroborated。"
            )
            j["evidence_quotes"] = [
                f"【{kind}/{host}】{t} | {u} | {_quote(s, 180)}"
                for host, kind, t, u, s in supporting[:4]
            ]
        else:
            j["evidence_note"] = (
                "已尝试搜索补证，但未找到足够的独立外部互证；保持 speculative。"
                if searches_used
                else j.get("evidence_note")
            )
        row["searches_used"] = searches_used

    meta["searches_used"] = used
    return judgments, meta


def build_graph(entities: dict, judgments_payload: dict) -> dict:
    judgments = judgments_payload.get("judgments") or []
    nodes = []
    for it in entities.get("items") or []:
        ent_names = []
        for e in it.get("entities") or []:
            if isinstance(e, dict) and e.get("name"):
                ent_names.append(e["name"])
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
    for j in judgments:
        judgment = j.get("judgment") or {}
        relation = judgment.get("relation")
        if not relation or relation == "none":
            continue
        conf = judgment.get("confidence") or "speculative"
        if conf == "corroborated":
            # Extra safety for automated path
            conf = "consistent"
            judgment["confidence"] = conf
            judgment["evidence_note"] = (
                (judgment.get("evidence_note") or "")
                + "；自动管线拒绝输出 corroborated，已降为 consistent。"
            )
        edges.append(
            {
                "from": str(j["id_a"]),
                "to": str(j["id_b"]),
                "relation": relation,
                "confidence": conf,
                "rationale": judgment.get("rationale") or "",
                "evidence": judgment.get("evidence_quotes") or [],
                "evidence_note": judgment.get("evidence_note")
                or "详见 evidence；自动今日管线默认保守标注。",
                "is_golden_sample": bool(j.get("is_golden_sample")),
                "cross_domain": j.get("cross_domain"),
            }
        )
    return {
        "snapshot_at": entities.get("snapshot_at") or judgments_payload.get("snapshot_at"),
        "generated_from": "today_pipeline: entities + judgments",
        "generated_at": now_bj_iso(),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
        "ui_hints": {
            "fold_confidence": ["speculative"],
            "evidence_label": "推测默认折叠；已作证需≥2独立外部来源（自动管线不会伪造）",
        },
    }


def emit_today_js(graph: dict, js_path: Path) -> None:
    js_path.parent.mkdir(parents=True, exist_ok=True)
    payload = "window.UNDERLINE_GRAPH_TODAY = " + json.dumps(graph, ensure_ascii=False) + ";\n"
    js_path.write_text(payload, encoding="utf-8")


def assert_safe_paths(out_dir: Path, today_js: Path | None) -> None:
    """Refuse to write into contest snapshot artifacts."""
    forbidden_names = {"graph_data.js"}
    if today_js and today_js.name in forbidden_names:
        raise RuntimeError(f"refusing to write contest artifact name: {today_js}")
    # Contest snapshot lives in underline/data/snapshot.json — out_dir must not be that folder's parent misuse
    contest_data = SCRIPT_DIR.parent / "data"
    if out_dir.resolve() == contest_data.resolve():
        raise RuntimeError("refusing to use contest data/ as today out_dir")


def run_pipeline(
    *,
    source: str,
    out_dir: Path,
    today_js: Path | None,
    fixture_path: Path | None,
    hot_limit: int = 30,
    max_pairs: int = 8,
    enable_search: bool = False,
    max_searches: int = 12,
) -> dict:
    assert_safe_paths(out_dir, today_js)
    out_dir.mkdir(parents=True, exist_ok=True)

    pull_meta: dict[str, Any] = {"source": source, "at": now_bj_iso()}

    if source == "fixture":
        if not fixture_path or not fixture_path.is_file():
            raise FileNotFoundError(f"夹具不存在：{fixture_path}")
        raw = load_json(fixture_path)
        snap = ensure_snapshot_shape(
            raw,
            source_label=f"fixture:{fixture_path.name}",
        )
        pull_meta["fixture"] = str(fixture_path)
        pull_meta["live"] = False
    elif source == "live":
        ready, info = cli_runner.cli_ready()
        pull_meta["cli"] = info
        if not ready:
            raise cli_runner.CliError(
                "cli_not_ready",
                info.get("reason") or "zhihu-cli 未就绪，无法拉取今日热榜",
                detail=info,
            )
        # Optional quota peek — soft failure
        quota_before = None
        try:
            quota_before = cli_runner.run_cli(["quota", "--api-id", "hot_list"], timeout=60)
        except cli_runner.CliError as exc:
            pull_meta["quota_before_error"] = exc.as_dict()
        cli_hot = cli_runner.hot(limit=hot_limit)
        snap = wrap_live_hot(cli_hot, quota_before=quota_before)
        pull_meta["live"] = True
    else:
        raise ValueError(f"unknown source: {source}")

    write_json(out_dir / "snapshot.json", snap)
    items = normalize_hot_items(snap)
    if not items:
        raise RuntimeError("热榜条目为空，拒绝写入今日图")

    entities = build_entities(snap, items)
    write_json(out_dir / "entities.json", entities)

    candidates = generate_candidates(entities, max_pairs=max_pairs)
    write_json(out_dir / "candidates.json", candidates)

    by_id = {str(it["id"]): it for it in entities.get("items") or []}
    judged = judge_offline(candidates.get("pairs") or [], by_id)

    receipt_dir = out_dir / "search_receipts"
    judged, search_meta = maybe_enrich_with_search(
        judged,
        enabled=enable_search and source == "live",
        max_total_searches=max_searches,
        receipt_dir=receipt_dir,
    )
    # Fixture path never calls search even if flag set (hard rule for this session / honesty)
    if enable_search and source == "fixture":
        search_meta = {
            "enabled": False,
            "searches_used": 0,
            "cap": max_searches,
            "note": "fixture mode refuses live search",
        }

    for r in judged:
        if r["judgment"].get("confidence") == "corroborated":
            raise RuntimeError("refusing fabricated corroborated")

    judgments_payload = {
        "generated_at": now_bj_iso(),
        "snapshot_at": entities.get("snapshot_at"),
        "method": (
            "today_pipeline offline speculative"
            + ("; capped search enrich" if search_meta.get("enabled") else "; no network search")
        ),
        "pair_count": len(judged),
        "search_meta": search_meta,
        "notes": [
            "corroborated 需要至少两个独立外部来源实质指向同一判定；热榜两条自身不算。",
            "自动今日管线默认 speculative；仅在显式开启搜索且多源互证时升 consistent。",
            "自动管线不会输出 corroborated。",
        ],
        "judgments": judged,
    }
    write_json(out_dir / "judgments.json", judgments_payload)

    graph = build_graph(entities, judgments_payload)
    graph["source_mode"] = source
    graph["pull_meta"] = {"source": source, "live": bool(pull_meta.get("live"))}
    write_json(out_dir / "graph.json", graph)

    if today_js is not None:
        emit_today_js(graph, today_js)

    meta = {
        "ok": True,
        "source": source,
        "snapshot_at": graph.get("snapshot_at"),
        "generated_at": graph.get("generated_at"),
        "node_count": graph.get("node_count"),
        "edge_count": graph.get("edge_count"),
        "out_dir": str(out_dir),
        "today_js": str(today_js) if today_js else None,
        "search_meta": search_meta,
        "pull_meta": pull_meta,
    }
    write_json(out_dir / "run_meta.json", meta)
    return {"meta": meta, "graph": graph}


def main() -> None:
    web_root = SCRIPT_DIR.parents[1] / "underline-web"
    default_out = web_root / "data" / "today"
    default_js = web_root / "assets" / "graph_data_today.js"
    default_fixture = default_out / "fixtures" / "hot_snapshot_fixture.json"

    parser = argparse.ArgumentParser(description="暗线今日热榜管线（只写 today/）")
    parser.add_argument("--source", choices=["fixture", "live"], default="fixture")
    parser.add_argument("--fixture", type=Path, default=default_fixture)
    parser.add_argument("--out-dir", type=Path, default=default_out)
    parser.add_argument("--today-js", type=Path, default=default_js)
    parser.add_argument("--no-js", action="store_true")
    parser.add_argument("--hot-limit", type=int, default=30)
    parser.add_argument("--max-pairs", type=int, default=8)
    parser.add_argument("--enable-search", action="store_true", help="live only; capped external search")
    parser.add_argument("--max-searches", type=int, default=12)
    args = parser.parse_args()

    # Env overrides for server.py
    env_source = os.environ.get("UNDERLINE_TODAY_SOURCE")
    if env_source in ("fixture", "live"):
        args.source = env_source
    if os.environ.get("UNDERLINE_TODAY_SEARCH", "").strip() in {"1", "true", "yes"}:
        args.enable_search = True

    today_js = None if args.no_js else args.today_js
    result = run_pipeline(
        source=args.source,
        out_dir=args.out_dir,
        today_js=today_js,
        fixture_path=args.fixture,
        hot_limit=args.hot_limit,
        max_pairs=args.max_pairs,
        enable_search=args.enable_search,
        max_searches=args.max_searches,
    )
    meta = result["meta"]
    print(
        json.dumps(
            {
                "ok": True,
                "source": meta["source"],
                "nodes": meta["node_count"],
                "edges": meta["edge_count"],
                "snapshot_at": meta["snapshot_at"],
                "out_dir": meta["out_dir"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    try:
        main()
    except cli_runner.CliError as exc:
        print(json.dumps({"ok": False, "error": exc.as_dict()}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # noqa: BLE001 — surface to server
        print(json.dumps({"ok": False, "error": {"code": "pipeline_error", "message": str(exc)}}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
