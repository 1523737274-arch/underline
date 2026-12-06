"""Model-backed pair judgment.

The model sees prompts/judge_prompt.txt plus the evidence texts and must
return one JSON object. Free-form prose is rejected. Validators keep the
product rules:

- no support in the evidence → relation none（无关联）
- quotes must be verbatim sentences from the provided evidence
- 已证实 requires at least two independent sources that each mention both
  sides in the same text, beyond a shared company or organization name
- contrary or reversing evidence refuses 已证实
- three confidence levels stay corroborated / consistent / speculative

When no API key is configured, or the model output fails validation, a
deterministic fallback applies the same validators. It does not invent a
hard-coded speculative association from the two hot-list titles.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Protocol, Sequence

from search_query import looks_contrary, markers_for_title, mentions_both_sides

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "judge_prompt.txt"

_RELATION_ALIAS = {
    "same_underlying_event": "same_underlying_event",
    "related": "related_topic",
    "related_topic": "related_topic",
    "none": "none",
}
_RELATION_LABEL = {
    "same_underlying_event": "同一底层事件",
    "related_topic": "相关话题",
    "none": "无关联",
}
_CONFIDENCE = {"corroborated", "consistent", "speculative"}
_FENCE = re.compile(r"^```(?:json)?\s*([\s\S]*?)\s*```$", re.IGNORECASE)
_MIN_QUOTE_CHARS = 8


class JudgmentValidationError(ValueError):
    """Model output or a candidate judgment broke the product contract."""


class ModelClientError(RuntimeError):
    """The judge model could not be called. Callers fall back; they do not guess."""


class ModelClient(Protocol):
    def complete(self, prompt: str) -> str:
        """Return the raw model text. Callers parse and validate it."""


def load_judge_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _scrub(text: str) -> str:
    cleaned = text or ""
    cleaned = re.sub(
        r"(?i)(api[_-]?key|access[_-]?secret|authorization|bearer|token)\s*[:=]\s*\S+",
        r"\1=[REDACTED]",
        cleaned,
    )
    cleaned = re.sub(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]+=*", "Bearer [REDACTED]", cleaned)
    return cleaned


def snapshot_documents(item_a: dict, item_b: dict) -> list[dict]:
    """Hot-list title/summary. These are inputs, not independent external sources."""
    docs = []
    for side, item in (("a", item_a or {}), ("b", item_b or {})):
        title = item.get("title") or ""
        summary = item.get("summary") or ""
        text = "\n".join(part for part in (title, summary) if part)
        docs.append(
            {
                "kind": "snapshot",
                "side": side,
                "title": title,
                "text": text,
                "url": item.get("url") or "",
                "source": "snapshot_title_summary",
                "host": f"snapshot-{side}",
            }
        )
    return docs


def document_host(doc: dict) -> str:
    host = str(doc.get("host") or "").strip().lower()
    if host:
        return host
    url = str(doc.get("url") or "")
    match = re.match(r"^https?://([^/]+)", url, re.IGNORECASE)
    if match:
        return match.group(1).lower()
    return "unknown"


def evidence_is_contrary(doc: dict) -> bool:
    if doc.get("contrary") is True or doc.get("reversing") is True:
        return True
    return looks_contrary(str(doc.get("text") or ""))


def _is_external(doc: dict) -> bool:
    return doc.get("kind") != "snapshot"


def dual_mention_docs(
    docs: Sequence[dict],
    markers_a: Sequence[str],
    markers_b: Sequence[str],
) -> list[dict]:
    """External sources whose own text discusses both sides' topics.

    A shared company or organization name does not qualify.
    """
    found = []
    for doc in docs:
        if not _is_external(doc):
            continue
        text = str(doc.get("text") or "")
        if mentions_both_sides(text, markers_a, markers_b):
            found.append(doc)
    return found


def quote_in_text(quote: str, text: str) -> bool:
    compact_quote = _compact(quote)
    if len(compact_quote) < _MIN_QUOTE_CHARS:
        return False
    return compact_quote in _compact(text)


def quote_in_docs(quote: str, docs: Sequence[dict]) -> bool:
    return any(quote_in_text(quote, str(doc.get("text") or "")) for doc in docs)


def assemble_judge_prompt(item_a: dict, item_b: dict, external_docs: Sequence[dict]) -> str:
    """Prompt file plus this pair's evidence. No extra material is added as fact."""
    base = load_judge_prompt().rstrip()
    lines = [
        base,
        "",
        "以下是本次判定的全部材料。只能使用这些文字，禁止补充未给出的事实。",
        "",
        "条目A标题：" + str((item_a or {}).get("title") or ""),
        "条目A摘要：" + str((item_a or {}).get("summary") or ""),
        "条目B标题：" + str((item_b or {}).get("title") or ""),
        "条目B摘要：" + str((item_b or {}).get("summary") or ""),
        "",
        "相关证据文本：",
    ]
    if not external_docs:
        lines.append("（无外部证据文本）")
    for index, doc in enumerate(external_docs, start=1):
        lines.append(
            f"[证据{index}] 来源={doc.get('source') or ''} 主机={document_host(doc)} URL={doc.get('url') or ''}"
        )
        lines.append(str(doc.get("text") or ""))
    lines.append("")
    lines.append(
        "补充硬规则（与产品契约一致，不得放宽）："
        "已证实 / corroborated 必须有同一条证据同时提到两侧，且至少两个独立来源都如此；"
        "只要存在否认、反转或相反证据，就不得输出 corroborated。"
        "多源一致 / consistent 的核心条件同样是有来源在同一文本中提到两侧。"
        "找不到支持时 relation 必须为 none（无关联）。"
        "evidence_quotes 必须是上面材料中的原句，禁止改写。"
        "只输出一个 JSON 对象，不要输出其它文字。"
    )
    return "\n".join(lines)


def parse_model_json(raw: str) -> dict:
    """Accept a JSON object, or one fenced JSON block. Reject prose."""
    text = (raw or "").strip()
    if not text:
        raise JudgmentValidationError("model output is empty")
    fenced = _FENCE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    if not text.startswith("{"):
        raise JudgmentValidationError("model output is not a JSON object")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise JudgmentValidationError("model output is not valid JSON") from exc
    if not isinstance(data, dict):
        raise JudgmentValidationError("model output JSON must be an object")
    return data


def _verbatim_excerpt(text: str) -> str:
    raw = (text or "").strip()
    if len(_compact(raw)) < _MIN_QUOTE_CHARS:
        return ""
    match = re.search(r"[^。！？!?\n]{8,}[。！？!?]?", raw)
    if match and len(_compact(match.group(0))) >= _MIN_QUOTE_CHARS:
        return match.group(0).strip()
    return raw[:180].strip()


def validate_judgment(
    judgment: dict,
    docs: Sequence[dict],
    *,
    markers_a: Sequence[str],
    markers_b: Sequence[str],
) -> dict:
    """Return a normalized judgment, or raise JudgmentValidationError."""
    if not isinstance(judgment, dict):
        raise JudgmentValidationError("judgment must be a JSON object")
    relation_raw = judgment.get("relation")
    if relation_raw not in _RELATION_ALIAS:
        raise JudgmentValidationError(f"unsupported relation: {relation_raw!r}")
    relation = _RELATION_ALIAS[str(relation_raw)]
    confidence = judgment.get("confidence")
    if relation == "none":
        if confidence in {"corroborated", "consistent"}:
            raise JudgmentValidationError("无关联不能标为已证实或多源一致")
        if confidence is None:
            confidence = "speculative"
        if confidence not in _CONFIDENCE:
            raise JudgmentValidationError(f"unsupported confidence: {confidence!r}")
    else:
        if confidence not in _CONFIDENCE:
            raise JudgmentValidationError(f"unsupported confidence: {confidence!r}")

    rationale = judgment.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        raise JudgmentValidationError("rationale required")

    quotes = judgment.get("evidence_quotes")
    if quotes is None and relation == "none":
        quotes = []
    if not isinstance(quotes, list) or any(not isinstance(quote, str) for quote in quotes):
        raise JudgmentValidationError("evidence_quotes must be a list of strings")

    if relation != "none":
        if not quotes:
            raise JudgmentValidationError("must quote specific original sentences from the evidence")
        for quote in quotes:
            if not quote_in_docs(quote, docs):
                raise JudgmentValidationError("quote is not an original sentence from the provided evidence")
    else:
        for quote in quotes:
            if quote and not quote_in_docs(quote, docs):
                raise JudgmentValidationError("quote is not an original sentence from the provided evidence")

    external = [doc for doc in docs if _is_external(doc)]
    dual = dual_mention_docs(docs, markers_a, markers_b)
    contrary = any(evidence_is_contrary(doc) for doc in external)
    dual_hosts = {document_host(doc) for doc in dual}

    known_dual_hosts = {host for host in dual_hosts if host and host != "unknown"}
    if confidence == "corroborated":
        if not dual:
            raise JudgmentValidationError("已证实被拒绝：没有同一来源同时提到两侧")
        if contrary:
            raise JudgmentValidationError("已证实被拒绝：存在相反或反转证据")
        if len(known_dual_hosts) < 2:
            raise JudgmentValidationError("已证实被拒绝：需要至少两个独立来源在各自文本中同时提到两侧")
        if not any(quote_in_docs(quote, dual) for quote in quotes):
            raise JudgmentValidationError("已证实被拒绝：引用必须来自同时提到两侧的来源原文")
    elif confidence == "consistent":
        if not dual:
            raise JudgmentValidationError("多源一致被拒绝：没有来源在同一文本中同时提到两侧")
        if len(known_dual_hosts) < 2:
            raise JudgmentValidationError("多源一致被拒绝：独立来源不足")
        if not any(quote_in_docs(quote, dual) for quote in quotes):
            raise JudgmentValidationError("多源一致被拒绝：引用必须来自同时提到两侧的来源原文")
    elif relation == "same_underlying_event" and not dual:
        raise JudgmentValidationError(
            "同一底层事件被拒绝：没有来源在同一文本中同时写到两侧各自的议题"
        )

    out = dict(judgment)
    out["relation"] = relation
    out["relation_label"] = _RELATION_LABEL[relation]
    out["confidence"] = confidence
    out["rationale"] = rationale.strip()
    out["evidence_quotes"] = list(quotes)
    out["validated"] = True
    return out


def _none_judgment(reason: str) -> dict:
    return {
        "relation": "none",
        "relation_label": "无关联",
        "confidence": "speculative",
        "rationale": reason,
        "evidence_quotes": [],
        "validated": True,
    }


def fallback_judgment(
    docs: Sequence[dict],
    *,
    markers_a: Sequence[str],
    markers_b: Sequence[str],
    reason: str,
) -> dict:
    """Deterministic judgment. Same validators as the model path. Never fabricates 已证实."""
    dual = dual_mention_docs(docs, markers_a, markers_b)
    contrary = any(evidence_is_contrary(doc) for doc in dual) or any(
        evidence_is_contrary(doc) for doc in docs if _is_external(doc)
    )
    hosts = {
        host
        for host in (document_host(doc) for doc in dual)
        if host and host != "unknown"
    }
    quotes = []
    for doc in dual:
        excerpt = _verbatim_excerpt(str(doc.get("text") or ""))
        if excerpt and excerpt not in quotes:
            quotes.append(excerpt)
        if len(quotes) >= 2:
            break

    candidate: dict[str, Any]
    if len(hosts) >= 2 and quotes:
        candidate = {
            "relation": "same_underlying_event",
            "confidence": "consistent",
            "rationale": (
                reason
                + " 至少两个独立来源在同一文本中同时提到两侧，达到多源一致；"
                + ("存在相反或反转证据，故不能标为已证实。" if contrary else "回退路径不自动升为已证实。")
            ),
            "evidence_quotes": quotes[:4],
        }
    elif dual and quotes:
        candidate = {
            "relation": "related_topic",
            "confidence": "speculative",
            "rationale": reason + " 已有来源在同一文本中同时提到两侧，但独立来源不足，保持推测。",
            "evidence_quotes": quotes[:2],
        }
    else:
        candidate = _none_judgment(reason + " 提供的证据没有支持两侧关联的内容，输出无关联。")
        return candidate

    try:
        return validate_judgment(candidate, docs, markers_a=markers_a, markers_b=markers_b)
    except JudgmentValidationError:
        return _none_judgment(reason + " 规则校验未通过，输出无关联。")


def _row_shell(pair: dict, item_a: dict, item_b: dict) -> dict:
    return {
        "id_a": str(pair.get("id_a") or ""),
        "id_b": str(pair.get("id_b") or ""),
        "title_a": (item_a or {}).get("title") or pair.get("title_a") or "",
        "title_b": (item_b or {}).get("title") or pair.get("title_b") or "",
        "url_a": (item_a or {}).get("url") or pair.get("url_a"),
        "url_b": (item_b or {}).get("url") or pair.get("url_b"),
        "is_golden_sample": bool(pair.get("is_golden_sample")),
        "cross_domain": pair.get("cross_domain"),
        "shared_entities": pair.get("shared_entities"),
    }


def _attach_judgment(row: dict, judgment: dict, *, path: str, source: str, note: str, error: str | None) -> dict:
    judgment = dict(judgment)
    judgment["evidence_source"] = source
    judgment["evidence_note"] = note
    judgment["judge_path"] = path
    if error:
        judgment["model_output_rejected"] = True
        judgment["model_error"] = _scrub(error)[:400]
    row = dict(row)
    row["judgment"] = judgment
    return row


def judge_with_model(
    pair: dict,
    item_a: dict,
    item_b: dict,
    external_docs: Sequence[dict] | None = None,
    *,
    markers_a: Sequence[str] | None = None,
    markers_b: Sequence[str] | None = None,
    client: ModelClient | None = None,
) -> dict:
    """Judge one pair from evidence. Missing client or bad model output falls back."""
    external = [dict(doc) for doc in (external_docs or [])]
    for doc in external:
        doc.setdefault("kind", "external")
    docs = snapshot_documents(item_a, item_b) + external
    side_a = list(markers_a) if markers_a is not None else markers_for_title(
        (item_a or {}).get("title") or "",
        None,
        (item_a or {}).get("summary") or "",
    )
    side_b = list(markers_b) if markers_b is not None else markers_for_title(
        (item_b or {}).get("title") or "",
        None,
        (item_b or {}).get("summary") or "",
    )
    shell = _row_shell(pair, item_a, item_b)

    if client is None:
        judgment = fallback_judgment(
            docs,
            markers_a=side_a,
            markers_b=side_b,
            reason="未配置判定模型。",
        )
        return _attach_judgment(
            shell,
            judgment,
            path="fallback_no_model",
            source="fallback_no_model",
            note="未配置 UNDERLINE_JUDGE_API_KEY，未调用模型；只按给定证据做确定性回退。",
            error=None,
        )

    prompt = assemble_judge_prompt(item_a, item_b, external)
    try:
        raw = client.complete(prompt)
    except (ModelClientError, OSError, TimeoutError, urllib.error.URLError) as exc:
        judgment = fallback_judgment(
            docs,
            markers_a=side_a,
            markers_b=side_b,
            reason="判定模型调用失败。",
        )
        return _attach_judgment(
            shell,
            judgment,
            path="fallback_invalid_model_output",
            source="fallback_after_model_error",
            note="模型调用失败，已拒绝该结果并回退到证据规则。",
            error=str(exc),
        )

    try:
        parsed = parse_model_json(raw)
        judgment = validate_judgment(parsed, docs, markers_a=side_a, markers_b=side_b)
    except JudgmentValidationError as exc:
        judgment = fallback_judgment(
            docs,
            markers_a=side_a,
            markers_b=side_b,
            reason="模型输出未通过结构化校验。",
        )
        return _attach_judgment(
            shell,
            judgment,
            path="fallback_invalid_model_output",
            source="fallback_after_rejected_model_output",
            note="模型输出不是合法判定 JSON，或违反引用 / 已证实规则，已拒绝并回退。",
            error=str(exc),
        )

    return _attach_judgment(
        shell,
        judgment,
        path="model",
        source="model:" + (os.environ.get("UNDERLINE_JUDGE_MODEL") or "configured"),
        note="模型仅根据提供的证据文本给出结构化判定，并已通过校验。",
        error=None,
    )


class OpenAICompatibleClient:
    """HTTPS chat-completions client. Constructed only when a key is configured."""

    def __init__(self, *, api_base: str, api_key: str, model: str, timeout: int = 60):
        self.api_base = (api_base or "").rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete(self, prompt: str) -> str:
        if not self.api_base.startswith("https://"):
            raise ModelClientError("judge API base must be https")
        if not self.api_key:
            raise ModelClientError("judge API key is empty")
        url = self.api_base + "/chat/completions"
        body = json.dumps(
            {
                "model": self.model,
                "temperature": 0,
                "messages": [
                    {
                        "role": "system",
                        "content": "你只输出一个 JSON 对象，不要输出其它文字。",
                    },
                    {"role": "user", "content": prompt},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                detail = ""
            raise ModelClientError(_scrub(f"judge HTTP {exc.code} {detail}")) from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise ModelClientError(_scrub(f"judge request failed: {exc}")) from exc
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelClientError("model response missing message content") from exc
        if not isinstance(content, str):
            raise ModelClientError("model response content is not text")
        return content


def client_from_env() -> OpenAICompatibleClient | None:
    """Return a client only when UNDERLINE_JUDGE_API_KEY is set. Otherwise None.

    Absence of a key is the normal offline path. This function does not read
    unrelated API keys and does not open a connection.
    """
    key = (os.environ.get("UNDERLINE_JUDGE_API_KEY") or "").strip()
    if not key:
        return None
    base = (os.environ.get("UNDERLINE_JUDGE_API_BASE") or "https://api.openai.com/v1").strip()
    model = (os.environ.get("UNDERLINE_JUDGE_MODEL") or "gpt-4o-mini").strip()
    return OpenAICompatibleClient(api_base=base, api_key=key, model=model)
