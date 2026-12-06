"""Structured judge: prompt, JSON, quotes, 无关联, and 已证实 gates. No network."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from model_judge import (  # noqa: E402
    JudgmentValidationError,
    OpenAICompatibleClient,
    assemble_judge_prompt,
    client_from_env,
    judge_with_model,
    parse_model_json,
    validate_judgment,
)
from search_query import markers_for_title  # noqa: E402

NVIDIA_A = "英伟达推迟提交10-Q，称内部控制存在重大缺陷，股价下跌约8%"
NVIDIA_A_SUMMARY = "NVIDIA 推迟向监管机构提交10-Q，理由是财务报告内部控制存在重大缺陷，盘中股价下跌约8%。"
NVIDIA_B = "如何看待英伟达CUDA护城河在2026年下半年松动？"
NVIDIA_B_SUMMARY = "市场讨论 NVIDIA CUDA 软件生态的护城河在2026年下半年是否松动。"
NVIDIA_BOTH = (
    "同一篇报道写到，英伟达推迟提交10-Q并承认内部控制存在重大缺陷，"
    "同时也讨论CUDA护城河是否松动。"
)

MARKERS_A = ["谷歌", "P-256"]
MARKERS_B = ["比特币", "43000"]

DUAL_ONE = (
    "12月3日，谷歌宣布淘汰 P-256，同日比特币跌破43000美元。"
)
DUAL_TWO = (
    "多家媒体称，谷歌停用 P-256 的消息传出后，比特币跌破43000美元。"
)
CONTRARY = (
    "谷歌调整 P-256 与比特币跌破43000被放在一起讨论，"
    "但目前没有证据证明两者是同一项发现，OpenAI 予以否认。"
)


def _docs():
    return [
        {
            "kind": "external",
            "host": "paper.example",
            "url": "https://paper.example/a",
            "source": "global",
            "text": DUAL_ONE,
        },
        {
            "kind": "external",
            "host": "news.example",
            "url": "https://news.example/b",
            "source": "global",
            "text": DUAL_TWO,
        },
    ]


class FakeClient:
    def __init__(self, text: str):
        self.text = text
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.text


class ParseTests(unittest.TestCase):
    def test_rejects_prose(self):
        with self.assertRaises(JudgmentValidationError):
            parse_model_json("这两条没有关联，我判断为已证实。")

    def test_rejects_prose_around_json(self):
        raw = '分析如下：{"relation":"none","confidence":"speculative","rationale":"无","evidence_quotes":[]}'
        with self.assertRaises(JudgmentValidationError):
            parse_model_json(raw)

    def test_rejects_invalid_json(self):
        with self.assertRaises(JudgmentValidationError):
            parse_model_json("{this is not json}")

    def test_accepts_fenced_json(self):
        raw = """```json
{"relation":"none","confidence":"speculative","rationale":"证据不足","evidence_quotes":[]}
```"""
        data = parse_model_json(raw)
        self.assertEqual(data["relation"], "none")


class ValidateTests(unittest.TestCase):
    def test_no_support_is_none(self):
        docs = [
            {"kind": "snapshot", "side": "a", "text": "谷歌淘汰 P-256 证书", "host": "snapshot-a"},
            {"kind": "snapshot", "side": "b", "text": "比特币跌破43000美元", "host": "snapshot-b"},
        ]
        out = validate_judgment(
            {
                "relation": "none",
                "confidence": "speculative",
                "rationale": "两条热榜标题各自成篇，没有一份证据同时支持两侧。",
                "evidence_quotes": [],
            },
            docs,
            markers_a=MARKERS_A,
            markers_b=MARKERS_B,
        )
        self.assertEqual(out["relation"], "none")
        self.assertEqual(out["relation_label"], "无关联")

    def test_must_cite_quotes(self):
        with self.assertRaises(JudgmentValidationError) as caught:
            validate_judgment(
                {
                    "relation": "related_topic",
                    "confidence": "speculative",
                    "rationale": "看起来相关",
                    "evidence_quotes": [],
                },
                _docs(),
                markers_a=MARKERS_A,
                markers_b=MARKERS_B,
            )
        self.assertIn("quote", str(caught.exception).lower())

    def test_rejects_invented_quote(self):
        with self.assertRaises(JudgmentValidationError):
            validate_judgment(
                {
                    "relation": "related_topic",
                    "confidence": "speculative",
                    "rationale": "引用不在证据里",
                    "evidence_quotes": ["这是模型编造的一句话，证据里没有。"],
                },
                _docs(),
                markers_a=MARKERS_A,
                markers_b=MARKERS_B,
            )

    def test_corroborated_refused_without_dual_mention(self):
        docs = [
            {
                "kind": "external",
                "host": "a.example",
                "url": "https://a.example/1",
                "text": "谷歌宣布淘汰 P-256 证书，迁移窗口只剩三个月。",
            },
            {
                "kind": "external",
                "host": "b.example",
                "url": "https://b.example/2",
                "text": "比特币跌破43000美元，日内跌幅很大。",
            },
        ]
        with self.assertRaises(JudgmentValidationError) as caught:
            validate_judgment(
                {
                    "relation": "same_underlying_event",
                    "confidence": "corroborated",
                    "rationale": "两边都有报道",
                    "evidence_quotes": [
                        "谷歌宣布淘汰 P-256 证书，迁移窗口只剩三个月。",
                        "比特币跌破43000美元，日内跌幅很大。",
                    ],
                },
                docs,
                markers_a=MARKERS_A,
                markers_b=MARKERS_B,
            )
        self.assertIn("同一来源", str(caught.exception))

    def test_corroborated_refused_when_contrary_evidence_exists(self):
        docs = _docs() + [
            {
                "kind": "external",
                "host": "deny.example",
                "url": "https://deny.example/3",
                "text": CONTRARY,
            }
        ]
        with self.assertRaises(JudgmentValidationError) as caught:
            validate_judgment(
                {
                    "relation": "same_underlying_event",
                    "confidence": "corroborated",
                    "rationale": "尽管有人否认，仍算已证实",
                    "evidence_quotes": [DUAL_ONE, DUAL_TWO],
                },
                docs,
                markers_a=MARKERS_A,
                markers_b=MARKERS_B,
            )
        self.assertIn("相反", str(caught.exception))

    def test_corroborated_refused_when_reversing_flag_set(self):
        docs = _docs()
        docs[1] = dict(docs[1], reversing=True)
        with self.assertRaises(JudgmentValidationError) as caught:
            validate_judgment(
                {
                    "relation": "same_underlying_event",
                    "confidence": "corroborated",
                    "rationale": "有反转标记仍想标已证实",
                    "evidence_quotes": [DUAL_ONE],
                },
                docs,
                markers_a=MARKERS_A,
                markers_b=MARKERS_B,
            )
        self.assertIn("相反", str(caught.exception))

    def test_corroborated_accepted_with_two_dual_sources_and_quotes(self):
        out = validate_judgment(
            {
                "relation": "same_underlying_event",
                "confidence": "corroborated",
                "rationale": "两家独立来源都在同一篇里写到谷歌 P-256 与比特币 43000。",
                "evidence_quotes": [DUAL_ONE, DUAL_TWO],
            },
            _docs(),
            markers_a=MARKERS_A,
            markers_b=MARKERS_B,
        )
        self.assertEqual(out["confidence"], "corroborated")
        self.assertTrue(out["validated"])

    def test_consistent_still_allowed_when_contrary_blocks_corroborated(self):
        docs = _docs() + [
            {
                "kind": "external",
                "host": "deny.example",
                "url": "https://deny.example/3",
                "text": CONTRARY,
            }
        ]
        out = validate_judgment(
            {
                "relation": "same_underlying_event",
                "confidence": "consistent",
                "rationale": "多源都提到两侧，但有否认，所以不是已证实。",
                "evidence_quotes": [DUAL_ONE],
            },
            docs,
            markers_a=MARKERS_A,
            markers_b=MARKERS_B,
        )
        self.assertEqual(out["confidence"], "consistent")
        self.assertNotEqual(out["confidence"], "corroborated")


class JudgeWithModelTests(unittest.TestCase):
    def test_prompt_file_is_consumed(self):
        client = FakeClient(
            '{"relation":"none","confidence":"speculative","rationale":"证据不足，无关联。","evidence_quotes":[]}'
        )
        item_a = {"title": "如何评价 OpenAI？", "summary": "OpenAI 发表了数学结果。"}
        item_b = {"title": "比特币跌破43000美元", "summary": "价格波动。"}
        row = judge_with_model({}, item_a, item_b, [], client=client)
        self.assertEqual(row["judgment"]["relation"], "none")
        self.assertEqual(row["judgment"]["relation_label"], "无关联")
        self.assertEqual(row["judgment"]["judge_path"], "model")
        prompt = client.prompts[0]
        self.assertIn("只能根据提供的证据文本进行判断", prompt)
        self.assertIn("不要输出任何 JSON 以外的文字", prompt)
        self.assertIn("OpenAI 发表了数学结果。", prompt)
        self.assertIn("无外部证据文本", prompt)

    def test_no_model_with_two_dual_sources_is_consistent_not_corroborated(self):
        row = judge_with_model(
            {"id_a": "1", "id_b": "2"},
            {"title": "谷歌淘汰 P-256", "summary": ""},
            {"title": "比特币跌破43000", "summary": ""},
            _docs(),
            markers_a=MARKERS_A,
            markers_b=MARKERS_B,
            client=None,
        )
        judgment = row["judgment"]
        self.assertEqual(judgment["judge_path"], "fallback_no_model")
        self.assertEqual(judgment["confidence"], "consistent")
        self.assertNotEqual(judgment["confidence"], "corroborated")
        self.assertTrue(judgment["evidence_quotes"])
        for quote in judgment["evidence_quotes"]:
            self.assertTrue(quote in DUAL_ONE or quote in DUAL_TWO)

    def test_no_model_one_dual_source_stays_speculative(self):
        row = judge_with_model(
            {},
            {"title": "谷歌淘汰 P-256", "summary": ""},
            {"title": "比特币跌破43000", "summary": ""},
            [_docs()[0]],
            markers_a=MARKERS_A,
            markers_b=MARKERS_B,
            client=None,
        )
        self.assertEqual(row["judgment"]["confidence"], "speculative")
        self.assertEqual(row["judgment"]["relation"], "related_topic")
        self.assertNotEqual(row["judgment"]["relation"], "none")

    def test_no_model_and_no_evidence_is_none(self):
        row = judge_with_model(
            {"id_a": "1", "id_b": "2"},
            {"title": "谷歌淘汰 P-256", "summary": "证书变更"},
            {"title": "比特币跌破43000", "summary": "价格下跌"},
            [],
            client=None,
        )
        judgment = row["judgment"]
        self.assertEqual(judgment["relation"], "none")
        self.assertEqual(judgment["relation_label"], "无关联")
        self.assertEqual(judgment["evidence_quotes"], [])
        self.assertEqual(judgment["judge_path"], "fallback_no_model")
        self.assertNotIn("离线假设", judgment["rationale"])

    def test_shared_nvidia_name_does_not_become_consistent(self):
        markers_a = markers_for_title(NVIDIA_A, None, NVIDIA_A_SUMMARY)
        markers_b = markers_for_title(NVIDIA_B, None, NVIDIA_B_SUMMARY)
        docs = []
        for index, host in enumerate(("a.example", "b.example", "c.example", "d.example")):
            docs.append(
                {
                    "kind": "external",
                    "host": host,
                    "url": f"https://{host}/nv-{index}",
                    "text": "英伟达（NVIDIA）今日股价波动，公司未披露其他具体事项。",
                }
            )
        docs.append(
            {
                "kind": "external",
                "host": "filing.example",
                "url": "https://filing.example/10q",
                "text": "英伟达推迟提交10-Q，称内部控制存在重大缺陷，股价下跌约8%。",
            }
        )
        docs.append(
            {
                "kind": "external",
                "host": "chips.example",
                "url": "https://chips.example/cuda",
                "text": "英伟达CUDA护城河是否松动，成为2026年下半年的讨论焦点。",
            }
        )
        row = judge_with_model(
            {"id_a": "nv-a", "id_b": "nv-b"},
            {"title": NVIDIA_A, "summary": NVIDIA_A_SUMMARY},
            {"title": NVIDIA_B, "summary": NVIDIA_B_SUMMARY},
            docs,
            markers_a=markers_a,
            markers_b=markers_b,
            client=None,
        )
        judgment = row["judgment"]
        self.assertEqual(judgment["relation"], "none")
        self.assertEqual(judgment["relation_label"], "无关联")
        self.assertNotEqual(judgment["relation"], "same_underlying_event")
        self.assertNotEqual(judgment["confidence"], "consistent")
        self.assertNotEqual(judgment["confidence"], "corroborated")

    def test_nvidia_source_that_discusses_both_topics_can_be_consistent(self):
        markers_a = markers_for_title(NVIDIA_A, None, NVIDIA_A_SUMMARY)
        markers_b = markers_for_title(NVIDIA_B, None, NVIDIA_B_SUMMARY)
        docs = [
            {
                "kind": "external",
                "host": "paper.example",
                "url": "https://paper.example/both",
                "text": NVIDIA_BOTH,
            },
            {
                "kind": "external",
                "host": "wire.example",
                "url": "https://wire.example/both",
                "text": "另一来源确认：英伟达内部控制存在重大缺陷并推迟10-Q，CUDA护城河松动也被写在同一篇里。",
            },
        ]
        row = judge_with_model(
            {"id_a": "nv-a", "id_b": "nv-b"},
            {"title": NVIDIA_A, "summary": NVIDIA_A_SUMMARY},
            {"title": NVIDIA_B, "summary": NVIDIA_B_SUMMARY},
            docs,
            markers_a=markers_a,
            markers_b=markers_b,
            client=None,
        )
        judgment = row["judgment"]
        self.assertEqual(judgment["relation"], "same_underlying_event")
        self.assertEqual(judgment["confidence"], "consistent")
        self.assertNotEqual(judgment["confidence"], "corroborated")
        self.assertTrue(judgment["evidence_quotes"])

    def test_model_same_event_label_refused_when_only_company_overlaps(self):
        markers_a = ["英伟达", "NVIDIA", "10-Q", "内部控制"]
        markers_b = ["英伟达", "NVIDIA", "CUDA", "护城河"]
        text = "英伟达（NVIDIA）今日股价波动，公司未披露其他具体事项。"
        with self.assertRaises(JudgmentValidationError) as caught:
            validate_judgment(
                {
                    "relation": "same_underlying_event",
                    "confidence": "speculative",
                    "rationale": "两边都提到英伟达，所以是同一事件。",
                    "evidence_quotes": [text],
                },
                [{"kind": "external", "host": "a.example", "url": "https://a.example/1", "text": text}],
                markers_a=markers_a,
                markers_b=markers_b,
            )
        self.assertIn("同一底层事件", str(caught.exception))

    def test_non_json_model_output_is_rejected(self):
        prose = "我认为这两条是同一事件，已证实，不需要 JSON。"
        client = FakeClient(prose)
        row = judge_with_model(
            {},
            {"title": "谷歌淘汰 P-256", "summary": ""},
            {"title": "比特币跌破43000", "summary": ""},
            [],
            client=client,
        )
        judgment = row["judgment"]
        self.assertEqual(judgment["judge_path"], "fallback_invalid_model_output")
        self.assertTrue(judgment["model_output_rejected"])
        self.assertNotEqual(judgment["rationale"], prose)
        self.assertNotIn(prose, judgment["rationale"])
        self.assertNotEqual(judgment["confidence"], "corroborated")
        self.assertEqual(judgment["relation"], "none")

    def test_illegal_corroborated_from_model_is_not_kept(self):
        client = FakeClient(
            '{"relation":"same_underlying_event","confidence":"corroborated",'
            '"rationale":"我觉得已证实","evidence_quotes":["谷歌淘汰 P-256 证书这件事。"]}'
        )
        row = judge_with_model(
            {},
            {"title": "谷歌淘汰 P-256 证书这件事", "summary": ""},
            {"title": "比特币跌破43000", "summary": ""},
            [
                {
                    "kind": "external",
                    "host": "a.example",
                    "url": "https://a.example/1",
                    "text": "只写了谷歌淘汰 P-256 证书这件事，没有另一侧。",
                }
            ],
            markers_a=MARKERS_A,
            markers_b=MARKERS_B,
            client=client,
        )
        self.assertNotEqual(row["judgment"]["confidence"], "corroborated")
        self.assertTrue(row["judgment"]["model_output_rejected"])

    def test_client_from_env_without_key_does_not_connect(self):
        import os

        saved = os.environ.pop("UNDERLINE_JUDGE_API_KEY", None)
        try:
            self.assertIsNone(client_from_env())
        finally:
            if saved is not None:
                os.environ["UNDERLINE_JUDGE_API_KEY"] = saved

    def test_non_https_client_refuses_before_network(self):
        client = OpenAICompatibleClient(api_base="http://example.invalid/v1", api_key="dummy", model="m")
        with self.assertRaises(Exception):
            client.complete("ping")

    def test_assemble_includes_external_sentence(self):
        prompt = assemble_judge_prompt(
            {"title": "甲", "summary": ""},
            {"title": "乙", "summary": ""},
            [{"source": "global", "host": "c.example", "url": "https://c.example/x", "text": DUAL_ONE}],
        )
        self.assertIn(DUAL_ONE, prompt)
        self.assertIn("不得放宽", prompt)


if __name__ == "__main__":
    unittest.main()
