"""Search queries for candidate-pair enrichment.

Each hot-list title is cleaned on its own. Question-style noise
(如何评价 / 怎么看 / 有何影响 and close variants) is removed; proper nouns
and numeric features stay. Entity names are used only when the cleaned
title is too short to query.

The two sides are never joined into one truncated-title query. Callers
search each side, then keep sources that mention both sides. A single
source mentioning both sides is the core condition for 多源一致 / 已证实.
"""
from __future__ import annotations

import re
from typing import Iterable, Sequence

from extract_entities import extract_entities

# Longer phrases must be stripped before their shorter prefixes.
_QUESTION_PHRASES: tuple[str, ...] = (
    "如何评价",
    "怎么评价",
    "怎样看待",
    "如何看待",
    "你怎么看",
    "怎么看",
    "怎样看",
    "有何影响",
    "有什么影响",
    "为什么会这样",
    "为什么",
    "怎么回事",
    "是怎么回事",
    "到底发现了什么",
    "到底",
    "有哪些",
    "意味着什么",
    "如何理解",
    "如何解读",
    "怎么解读",
    "怎么办",
    "是否",
    "还会持续",
    "还会不会",
)

_STOP = {
    "如何",
    "怎么",
    "怎样",
    "是否",
    "为什么",
    "什么",
    "还是",
    "一个",
    "我们",
    "他们",
    "可以",
    "没有",
    "这个",
    "那个",
    "以及",
    "进行",
    "已经",
    "自己",
    "因为",
    "所以",
    "如果",
    "但是",
    "或者",
    "一种",
    "相关",
    "问题",
    "表示",
    "认为",
    "可能",
    "已经",
    "没有",
    "今天",
    "近日",
    "消息",
}

# All-caps / short Latin tokens that are not event identities.
_WEAK_LATIN = {"AI", "APP", "IT", "OK", "PR", "CA", "GT", "US", "UK"}

# Denial / reversal. If any retrieved source says this, 已证实 is refused.
CONTRARY_PHRASES: tuple[str, ...] = (
    "没有证据证明",
    "没有证据表明",
    "没有证据显示",
    "予以否认",
    "明确否认",
    "紧急否认",
    "否认了",
    "否认这一",
    "否认该",
    "辟谣",
    "并非同一",
    "不是同一事件",
    "不是同一件事",
    "不足以证明",
    "证伪",
    "与事实不符",
    "并不成立",
    "说法不成立",
    "发生反转",
    "已被推翻",
    "相反的证据",
    "相反证据",
)

_MIN_CLEAN_CHARS = 4
_QUERY_LIMIT = 80


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def looks_contrary(text: str) -> bool:
    blob = text or ""
    return any(phrase in blob for phrase in CONTRARY_PHRASES)


def _strip_phrases(clause: str) -> str:
    out = clause
    for phrase in sorted(_QUESTION_PHRASES, key=len, reverse=True):
        out = out.replace(phrase, " ")
    out = re.sub(r"[吗呢啊呀吧]+$", "", out.strip())
    out = re.sub(r"(^|\s)[你我他她它](?=\s|$)", " ", out)
    return re.sub(r"\s+", " ", out).strip()


def _is_question_clause(clause: str) -> bool:
    """Drop a clause that is only a question stem, not the event itself.

    A short proper noun such as 「特斯拉」is kept. The caller falls back to
    entities only when the whole cleaned title is still too short.
    """
    compact = _compact(clause)
    if not compact:
        return True
    stripped = _compact(_strip_phrases(clause))
    stripped = re.sub(r"[吗呢啊呀吧]+", "", stripped)
    if "到底" in compact and (compact.endswith("什么") or "发现了什么" in compact):
        without_question = re.sub(r"[吗呢啊呀吧什么]+", "", stripped)
        if len(without_question) < _MIN_CLEAN_CHARS:
            return True
    if len(stripped) < 2:
        return True
    if re.fullmatch(r"(为什么会这样|怎么办|是否|有何影响|有什么影响|怎么看|如何评价)", compact):
        return True
    return False


def clean_title(title: str) -> str:
    """Remove question-style noise; keep the event wording, names, and numbers."""
    text = (title or "").strip()
    if not text:
        return ""
    text = re.sub(r"[《》「」『』“”\"']", " ", text)
    kept: list[str] = []
    for seg in re.split(r"[？?]+", text):
        for clause in re.split(r"[。！!；;]+", seg):
            clause = clause.strip(" ，,、 \t")
            if not clause or _is_question_clause(clause):
                continue
            cleaned = _strip_phrases(clause)
            cleaned = re.sub(r"[，,、：:]+", " ", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" ，,、 ")
            if cleaned:
                kept.append(cleaned)
    return re.sub(r"\s+", " ", " ".join(kept)).strip()


def _entity_names(entities: Sequence[object] | None) -> list[str]:
    names: list[str] = []
    for ent in entities or []:
        if isinstance(ent, dict):
            name = str(ent.get("name") or "").strip()
        else:
            name = str(ent).strip()
        if name and name not in names and name not in _STOP:
            names.append(name)
    names.sort()
    return names


def _too_short(cleaned: str) -> bool:
    return len(_compact(cleaned)) < _MIN_CLEAN_CHARS


def _cap_query(text: str, limit: int = _QUERY_LIMIT) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.strip()


def build_query(title: str, entities: Sequence[object] | None = None) -> str:
    """Clean one title into a search query.

    Entity names are the fallback only when cleaning leaves almost nothing
    (for example a title that was only 「如何评价」).
    """
    cleaned = clean_title(title)
    if _too_short(cleaned):
        fallback = " ".join(_entity_names(entities))
        if fallback:
            return _cap_query(fallback)
    return _cap_query(cleaned)


def queries_for_pair(
    title_a: str,
    title_b: str,
    entities_a: Sequence[object] | None = None,
    entities_b: Sequence[object] | None = None,
) -> tuple[str, str]:
    """Return one query per side. Never a concatenation of both titles."""
    query_a = build_query(title_a, entities_a)
    query_b = build_query(title_b, entities_b)
    _reject_concatenated_query(query_a, title_a, title_b)
    _reject_concatenated_query(query_b, title_a, title_b)
    return query_a, query_b


def concatenated_title_query(title_a: str, title_b: str) -> str:
    """The previous query shape: both titles truncated and joined."""
    return f"{(title_a or '')[:18]} {(title_b or '')[:18]}".strip()


def _reject_concatenated_query(query: str, title_a: str, title_b: str) -> None:
    banned = concatenated_title_query(title_a, title_b)
    if banned and query.strip() == banned:
        raise RuntimeError("refusing concatenated truncated-title search query")
    left = (title_a or "")[:18]
    right = (title_b or "")[:18]
    if left and right and left != right and left in query and right in query:
        raise RuntimeError("refusing search query that still mixes both truncated titles")


def _add_marker(found: list[str], seen: set[str], name: str) -> None:
    name = (name or "").strip()
    if len(name) < 2 or name in seen or name in _STOP:
        return
    if re.fullmatch(r"[A-Za-z]{2}", name) and name.upper() in _WEAK_LATIN:
        return
    if re.fullmatch(r"(?:19|20)\d{2}", name):
        return
    seen.add(name)
    found.append(name)


def markers_for_title(
    title: str,
    entities: Sequence[object] | None = None,
    summary: str = "",
) -> list[str]:
    """Proper nouns and numeric features that identify one side."""
    cleaned = clean_title(title)
    text = f"{cleaned}\n{title or ''}\n{summary or ''}"
    found: list[str] = []
    seen: set[str] = set()
    for name in _entity_names(entities):
        _add_marker(found, seen, name)
    for name in extract_entities(title or "", summary or ""):
        _add_marker(found, seen, name)
    for tok in re.findall(
        r"[A-Za-z]+(?:-[A-Za-z0-9]+)+|[A-Za-z]{2,}|\d{4,}(?:\.\d+)?|\d+\.\d+",
        text,
    ):
        _add_marker(found, seen, tok)
    return found


def text_mentions_side(text: str, markers: Iterable[str]) -> bool:
    blob = text or ""
    if not blob:
        return False
    return any(marker and marker in blob for marker in markers)


def host_from_url(url: str) -> str:
    match = re.match(r"^https?://([^/]+)", url or "", re.IGNORECASE)
    return match.group(1).lower() if match else ""


def pool_side_hits(hits_a: Sequence[dict], hits_b: Sequence[dict]) -> list[dict]:
    """Merge per-side result lists. Flag URLs that showed up on both sides."""
    urls_a = {hit.get("url") for hit in hits_a if hit.get("url")}
    urls_b = {hit.get("url") for hit in hits_b if hit.get("url")}
    overlap = urls_a & urls_b
    pooled: list[dict] = []
    seen: set[str] = set()
    for origin, group in (("a", hits_a), ("b", hits_b)):
        for hit in group:
            url = str(hit.get("url") or "")
            key = url or f"{origin}:{hit.get('title') or hit.get('text') or ''}"
            if key in seen:
                continue
            seen.add(key)
            row = dict(hit)
            row["retrieved_for_both_queries"] = bool(url and url in overlap)
            pooled.append(row)
    return pooled


def classify_search_hits(
    hits: Sequence[dict],
    markers_a: Sequence[str],
    markers_b: Sequence[str],
) -> list[dict]:
    """Mark which retrieved sources mention both sides.

    `mentions_both` is the core condition. URL overlap alone does not set it.
    """
    classified: list[dict] = []
    for hit in hits:
        title = str(hit.get("title") or "")
        snippet = str(hit.get("snippet") or hit.get("text") or "")
        text = f"{title} {snippet}".strip() if snippet and snippet != title else (title or snippet)
        if hit.get("text") and not hit.get("snippet"):
            text = str(hit.get("text") or "").strip() or text
        mentions_a = text_mentions_side(text, markers_a)
        mentions_b = text_mentions_side(text, markers_b)
        url = str(hit.get("url") or "")
        row = dict(hit)
        row.update(
            {
                "title": title,
                "url": url,
                "text": text,
                "kind": "external",
                "host": (str(hit.get("host") or "").strip().lower() or host_from_url(url)),
                "mentions_a": mentions_a,
                "mentions_b": mentions_b,
                "mentions_both": bool(mentions_a and mentions_b),
                "contrary": bool(hit.get("contrary")) or looks_contrary(text),
            }
        )
        classified.append(row)
    return classified


def sources_mentioning_both(
    hits: Sequence[dict],
    markers_a: Sequence[str],
    markers_b: Sequence[str],
) -> list[dict]:
    """Intersection used for 多源一致 / 已证实: one source names both sides."""
    return [
        hit
        for hit in classify_search_hits(hits, markers_a, markers_b)
        if hit["mentions_both"]
    ]
