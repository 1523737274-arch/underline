"""Query cleaning and dual-mention intersection. No network."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from search_query import (  # noqa: E402
    build_query,
    classify_search_hits,
    clean_title,
    concatenated_title_query,
    markers_for_title,
    mentions_both_sides,
    pool_side_hits,
    queries_for_pair,
    sources_mentioning_both,
)

NVIDIA_A = "英伟达推迟提交10-Q，称内部控制存在重大缺陷，股价下跌约8%"
NVIDIA_A_SUMMARY = "NVIDIA 推迟向监管机构提交10-Q，理由是财务报告内部控制存在重大缺陷，盘中股价下跌约8%。"
NVIDIA_B = "如何看待英伟达CUDA护城河在2026年下半年松动？"
NVIDIA_B_SUMMARY = "市场讨论 NVIDIA CUDA 软件生态的护城河在2026年下半年是否松动。"

TITLE_A = "谷歌突然宣布淘汰P-256 CA证书，只留下三个多月的迁移时间，为什么会这样？AI 到底发现了什么？"
TITLE_B = "比特币跌破43000美元，日内跌超16%，创2024年2月以来新低，还会持续下跌吗？"


class CleanTitleTests(unittest.TestCase):
    def test_strips_ruhe_pingjia_and_keeps_names(self):
        title = "如何评价 OpenAI 公开最新成果，宣称否定四维光滑庞加莱猜想？"
        query = build_query(title, ["不应该出现的实体XYZ"])
        self.assertNotIn("如何评价", query)
        self.assertNotIn("XYZ", query)
        self.assertIn("OpenAI", query)
        self.assertIn("庞加莱", query)

    def test_strips_zenme_kan_and_keeps_code(self):
        query = build_query("怎么看谷歌淘汰 P-256？", ["别的实体"])
        self.assertNotIn("怎么看", query)
        self.assertIn("谷歌", query)
        self.assertIn("P-256", query)
        self.assertNotIn("别的实体", query)

    def test_strips_youhe_yingxiang(self):
        query = build_query("美联储加息对新兴市场有何影响", None)
        self.assertNotIn("有何影响", query)
        self.assertIn("美联储", query)
        self.assertIn("新兴市场", query)

    def test_short_title_falls_back_to_entities(self):
        query = build_query("如何评价？", ["庞加莱", "OpenAI"])
        self.assertNotIn("如何评价", query)
        self.assertIn("OpenAI", query)
        self.assertIn("庞加莱", query)

    def test_zenme_kan_only_falls_back(self):
        query = build_query("这件事怎么看？", ["DeepSeek"])
        self.assertNotIn("怎么看", query)
        self.assertEqual(query, "DeepSeek")

    def test_youhe_yingxiang_only_falls_back(self):
        query = build_query("此事有何影响？", ["特朗普", "核电"])
        self.assertNotIn("有何影响", query)
        self.assertIn("特朗普", query)
        self.assertIn("核电", query)

    def test_keeps_proper_noun_when_no_entities(self):
        query = build_query("如何评价特斯拉？", None)
        self.assertNotIn("如何评价", query)
        self.assertIn("特斯拉", query)

    def test_keeps_numeric_features(self):
        query = build_query(TITLE_B, None)
        self.assertIn("比特币", query)
        self.assertIn("43000", query)
        self.assertNotIn("还会持续", query)
        self.assertNotIn("吗", query)
        self.assertNotIn("？", query)

    def test_google_title_drops_question_tail(self):
        query = clean_title(TITLE_A)
        self.assertIn("谷歌", query)
        self.assertIn("P-256", query)
        self.assertNotIn("为什么会这样", query)
        self.assertNotIn("到底发现了什么", query)
        self.assertNotIn("43000", query)


class SeparateSideQueryTests(unittest.TestCase):
    def test_does_not_concatenate_truncated_titles(self):
        query_a, query_b = queries_for_pair(TITLE_A, TITLE_B, ["谷歌", "P-256"], ["比特币"])
        banned = concatenated_title_query(TITLE_A, TITLE_B)
        self.assertNotEqual(query_a, banned)
        self.assertNotEqual(query_b, banned)
        self.assertNotIn(banned, query_a)
        self.assertNotIn(banned, query_b)
        self.assertIn("P-256", query_a)
        self.assertNotIn("43000", query_a)
        self.assertIn("43000", query_b)
        self.assertNotIn("P-256", query_b)
        self.assertNotIn(TITLE_A[:18], query_b)
        self.assertNotIn(TITLE_B[:18], query_a)

    def test_queries_are_two_values(self):
        pair = queries_for_pair("如何评价 OpenAI 的数学结果？", "比特币跌破43000美元还会跌吗？")
        self.assertEqual(len(pair), 2)
        self.assertNotEqual(pair[0], pair[1])


class IntersectionTests(unittest.TestCase):
    def test_only_sources_that_mention_both_sides(self):
        markers_a = ["谷歌", "P-256"]
        markers_b = ["比特币", "43000"]
        hits = [
            {
                "title": "谷歌淘汰 P-256",
                "snippet": "Mozilla 确认证书变更",
                "url": "https://a.example/only-a",
            },
            {
                "title": "比特币跌破43000",
                "snippet": "日内大跌",
                "url": "https://b.example/only-b",
            },
            {
                "title": "P-256 传闻与币价",
                "snippet": "谷歌淘汰 P-256 后比特币跌破43000",
                "url": "https://c.example/both",
            },
        ]
        both = sources_mentioning_both(hits, markers_a, markers_b)
        self.assertEqual([hit["url"] for hit in both], ["https://c.example/both"])
        classified = classify_search_hits(hits, markers_a, markers_b)
        by_url = {hit["url"]: hit for hit in classified}
        self.assertFalse(by_url["https://a.example/only-a"]["mentions_both"])
        self.assertFalse(by_url["https://b.example/only-b"]["mentions_both"])
        self.assertTrue(by_url["https://c.example/both"]["mentions_both"])

    def test_url_overlap_is_not_enough_without_dual_mention(self):
        shared = "https://news.example/item"
        hits_a = [{"title": "只谈谷歌 P-256", "snippet": "证书", "url": shared}]
        hits_b = [{"title": "只谈比特币跌破43000", "snippet": "价格", "url": shared}]
        pooled = pool_side_hits(hits_a, hits_b)
        self.assertEqual(len(pooled), 1)
        self.assertTrue(pooled[0]["retrieved_for_both_queries"])
        both = sources_mentioning_both(pooled, ["P-256", "谷歌"], ["比特币", "43000"])
        self.assertEqual(both, [])

    def test_shared_company_name_is_not_dual_mention(self):
        markers_a = markers_for_title(NVIDIA_A, None, NVIDIA_A_SUMMARY)
        markers_b = markers_for_title(NVIDIA_B, None, NVIDIA_B_SUMMARY)
        self.assertIn("英伟达", markers_a)
        self.assertIn("英伟达", markers_b)
        self.assertTrue(any(token in markers_a for token in ("10-Q", "内部控制", "重大缺陷")))
        self.assertTrue(any(token in markers_b for token in ("CUDA", "护城河")))

        company_only = "英伟达（NVIDIA）今日股价波动，公司未披露其他具体事项。"
        side_a_only = "英伟达推迟提交10-Q，称内部控制存在重大缺陷，股价下跌约8%。"
        side_b_only = "英伟达CUDA护城河是否松动，成为2026年下半年的讨论焦点。"
        both_topics = (
            "同一篇报道写到，英伟达推迟提交10-Q并承认内部控制存在重大缺陷，"
            "同时也讨论CUDA护城河是否松动。"
        )
        self.assertFalse(mentions_both_sides(company_only, markers_a, markers_b))
        self.assertFalse(mentions_both_sides(side_a_only, markers_a, markers_b))
        self.assertFalse(mentions_both_sides(side_b_only, markers_a, markers_b))
        self.assertTrue(mentions_both_sides(both_topics, markers_a, markers_b))

        hits = [
            {"title": company_only, "snippet": "", "url": f"https://nv.example/{i}"}
            for i in range(14)
        ]
        hits.append({"title": both_topics, "snippet": "", "url": "https://both.example/nv"})
        both = sources_mentioning_both(hits, markers_a, markers_b)
        self.assertEqual([hit["url"] for hit in both], ["https://both.example/nv"])

    def test_shared_org_alias_alone_is_not_enough(self):
        markers_a = ["NVIDIA", "10-Q"]
        markers_b = ["英伟达", "CUDA"]
        self.assertFalse(
            mentions_both_sides("NVIDIA 即英伟达，除此之外没有具体事件。", markers_a, markers_b)
        )
        self.assertTrue(
            mentions_both_sides("NVIDIA 推迟10-Q，同时 CUDA 护城河受到质疑。", markers_a, markers_b)
        )

    def test_unlisted_shared_org_alone_is_not_enough(self):
        markers_a = ["字节跳动", "内控缺陷"]
        markers_b = ["字节跳动", "推荐算法"]
        self.assertFalse(mentions_both_sides("字节跳动今日召开例会。", markers_a, markers_b))
        self.assertTrue(
            mentions_both_sides("字节跳动被曝内控缺陷，同时调整推荐算法。", markers_a, markers_b)
        )

    def test_url_intersection_kept_once(self):
        url = "https://both.example/story"
        pooled = pool_side_hits(
            [{"title": "甲", "url": url, "snippet": "谷歌 P-256 比特币 43000"}],
            [{"title": "甲", "url": url, "snippet": "谷歌 P-256 比特币 43000"}],
        )
        self.assertEqual(len(pooled), 1)
        self.assertTrue(pooled[0]["retrieved_for_both_queries"])


if __name__ == "__main__":
    unittest.main()
