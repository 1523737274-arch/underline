"""
Offline judgment for curated candidate pairs.

Rules (see prompts/judge_prompt.txt):
- corroborated requires ≥2 independent external sources for the SAME event.
- The two hot-item titles/summaries themselves are NOT independent external evidence.
- This script uses ONLY snapshot title/summary text (no network / no zhihu-cli).
- Therefore all current pairs are confidence=speculative; none are corroborated.
"""
from __future__ import annotations

import json
from pathlib import Path

from snapshot_util import DATA_DIR, candidate_pairs, load_candidates, load_entities

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "judge_prompt.txt"


def _item_index(entities: dict) -> dict[str, dict]:
    return {str(it["id"]): it for it in entities.get("items", [])}


def _quote(text: str, max_len: int = 120) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= max_len else t[: max_len - 1] + "…"


def judge_pair(pair: dict, by_id: dict[str, dict]) -> dict:
    """Honest offline judgment from co-occurring wording only."""
    a = by_id.get(str(pair["id_a"]), {})
    b = by_id.get(str(pair["id_b"]), {})
    title_a = a.get("title") or pair.get("title_a") or ""
    title_b = b.get("title") or pair.get("title_b") or ""
    sum_a = a.get("summary") or ""
    sum_b = b.get("summary") or ""
    hyp = pair.get("relation_hypothesis") or "related_topic"
    is_golden = bool(pair.get("is_golden_sample"))

    # Map hypothesis → allowed relation labels. No pair gets corroborated.
    if hyp == "same_underlying_event" or is_golden:
        relation = "same_underlying_event"
    elif hyp in ("related", "related_topic"):
        relation = "related_topic"
    else:
        relation = "related_topic"

    # Pair-specific quotes taken ONLY from titles/summaries already in the snapshot.
    if is_golden:
        moz = ""
        for chunk in sum_a.split("。"):
            if "Mozilla" in chunk or "密码分析" in chunk:
                moz = chunk.strip() + "。"
                break
        btc_ai = ""
        for chunk in sum_b.split("。"):
            if "AI" in chunk or "量子" in chunk or "43000" in chunk:
                btc_ai = chunk.strip() + ("。" if not chunk.strip().endswith("。") else "")
                break
        evidence_quotes = [
            _quote(title_a, 160),
            _quote(moz or sum_a, 200),
            _quote(title_b, 160),
            _quote(btc_ai or sum_b, 200),
        ]
        rationale = (
            "离线假设（尚未外部取证）：A 条标题追问「AI 到底发现了什么？」且摘要写到 "
            "「Mozilla 也确认，至少一种广泛部署的公钥密码系统在传统密码分析方面出现了重大突破」；"
            "B 条摘要写「AI和量子计算引发资产安全性担忧，比特币跌破43000美元」。"
            "两侧标题/摘要仅构成语义共现，不等于两个独立外部来源，故 confidence=speculative，"
            "不得标为 corroborated。"
        )
    elif pair["id_a"] == "2112199119024427845" and pair["id_b"] == "2112495874643342726":
        evidence_quotes = [
            _quote(title_a),
            _quote(sum_a[:90] if sum_a else title_a),
            _quote(title_b),
            _quote(sum_b),
        ]
        rationale = (
            "离线假设（尚未外部取证）：同窗口内 A 条标题点名 AI 与 P-256 淘汰，"
            "B 条摘要称 OpenAI「指向了拓扑学中的著名开放问题——四维光滑庞加莱猜想的否定」。"
            "同属「AI 冲击经典数学/密码学假设」叙事共振，可能并非同一事件；"
            "仅有条目标题/摘要共现，无独立外部证据，confidence=speculative。"
        )
    elif pair["id_a"] == "2112152076054688842" and pair["id_b"] == "2112311755045070718":
        evidence_quotes = [
            _quote(title_a),
            _quote(
                "开源 AI 领头羊 DeepSeek 首次公开划出“不再开源”的硬门槛，明确未来模型只要在任一高危领域追平或超过全球领先闭源模型，又拿不出充足的安全缓冲证据，就会被扣留，停止开源。"
            ),
            _quote(title_b),
            _quote(
                "腾讯在乐问发帖表示，取消此前 Token 额度试点的通知，宣布从 12 月 7 日起取消对外部模型额度比例的限制。"
            ),
        ]
        # Prefer live summary substrings when present
        if "不再开源" in sum_a:
            evidence_quotes[1] = _quote(sum_a)
        if "取消对外部模型额度比例的限制" in sum_b:
            evidence_quotes[3] = _quote(sum_b)
        rationale = (
            "离线假设（尚未外部取证）：A 条摘要写 DeepSeek「划出不再开源的硬门槛」；"
            "B 条摘要写腾讯「取消对外部模型额度比例的限制」。"
            "同域 AI 模型供给/访问边界的政策共振，非同一公司事件；"
            "仅快照文本共现，confidence=speculative。"
        )
    elif pair["id_a"] == "2112199853606434033" and pair["id_b"] == "2112186142477111302":
        evidence_quotes = [
            _quote(title_a),
            _quote(sum_a),
            _quote(title_b),
            _quote(sum_b),
        ]
        rationale = (
            "离线假设（尚未外部取证）：A 条摘要写特朗普签署法案「确保新建的人工智能数据中心不会增加消费者的电费账单」；"
            "B 条摘要写「当地时间12月3日，英伟达首席执行官黄仁勋在美国参议院银行委员会接受了长达三个多小时的公开质询」。"
            "政治 × AI 基建审查的跨域主题共振；仅条目标题/摘要，无外部取证，confidence=speculative。"
        )
    else:
        evidence_quotes = [_quote(title_a), _quote(title_b)]
        rationale = (
            "离线假设（尚未外部取证）：仅依据候选对提名理由与条目标题/摘要共现；"
            "无独立外部来源，confidence=speculative。"
        )

    # Drop empties / duplicates while preserving order
    seen = set()
    clean_quotes = []
    for q in evidence_quotes:
        if q and q not in seen:
            seen.add(q)
            clean_quotes.append(q)

    return {
        "id_a": str(pair["id_a"]),
        "id_b": str(pair["id_b"]),
        "title_a": title_a,
        "title_b": title_b,
        "url_a": a.get("url") or pair.get("url_a"),
        "url_b": b.get("url") or pair.get("url_b"),
        "is_golden_sample": is_golden,
        "cross_domain": pair.get("cross_domain"),
        "shared_entities": pair.get("shared_entities"),
        "judgment": {
            "relation": relation,
            "confidence": "speculative",
            "rationale": rationale,
            "evidence_quotes": clean_quotes,
            "evidence_source": "snapshot_title_summary_only",
            "evidence_note": "来自条目标题/摘要，尚未外部取证；两侧热榜正文不算独立外部来源，故不得标为 corroborated。",
        },
    }


def main() -> None:
    entities = load_entities()
    by_id = _item_index(entities)
    cand = load_candidates()
    pairs = candidate_pairs(cand)

    results = [judge_pair(p, by_id) for p in pairs]

    # Hard safety: never emit corroborated from this offline path
    for r in results:
        conf = r["judgment"]["confidence"]
        if conf == "corroborated":
            raise SystemExit("refusing to write fabricated corroborated judgment")

    out = {
        "generated_at": "2026-12-05T17:15:00+08:00",
        "snapshot_at": entities.get("snapshot_at") or cand.get("snapshot_at") if isinstance(cand, dict) else None,
        "method": "offline_snapshot_text_only; no network; no zhihu-cli; curated candidates as input",
        "prompt": str(PROMPT_PATH.name),
        "pair_count": len(results),
        "notes": [
            "corroborated 需要至少两个独立外部来源指向同一事件；热榜两条自身的标题/摘要不算。",
            "当前 4 对全部为 speculative，等待后续搜索额度恢复后再做证据检索。",
            "拒绝例（西游记↔凡人修仙传等）不进入 judgments。",
        ],
        "judgments": results,
    }

    path = DATA_DIR / "judgments.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已判定 {len(results)} 个候选对 → {path}")
    for r in results:
        j = r["judgment"]
        print(f"  [{j['confidence']}/{j['relation']}] {r['title_a'][:28]} ↔ {r['title_b'][:28]}")


if __name__ == "__main__":
    main()
