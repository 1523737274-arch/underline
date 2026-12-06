"""Today pipeline wiring: separate-side search and judge fallback. No live APIs."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import cli_runner  # noqa: E402
import today_pipeline as pipeline  # noqa: E402

FROZEN = {
    "web/graph_data.js": "6407bf2ca4d6f6554328792fb34133825636f409d9467ba6cb5453eb6e6a795c",
    "data/judgments.json": "82227e8c94ae16026f25a0157a4cdbbfb862f9f0a1a217ff0942d88481f6c09e",
    "data/graph.json": "b6d5fde1567514c3a3ed2563661e01fc203fd6ba6dd009d7aa371bfbfb69fa57",
    "data/snapshot.json": "4cdb771ef13bc2993b3195b193767cb09a398cb2d9b780f060fedce52ea3c2d3",
    "prompts/judge_prompt.txt": "81bc2c2435bba1fb8a407a18d7822c9407cabd2b2809b6c88e81a2c233def140",
}

TITLE_A = "谷歌突然宣布淘汰P-256 CA证书，只留下三个多月的迁移时间，为什么会这样？AI 到底发现了什么？"
TITLE_B = "比特币跌破43000美元，日内跌超16%，创2024年2月以来新低，还会持续下跌吗？"


class FrozenSnapshotTests(unittest.TestCase):
    def test_demo_files_are_bit_for_bit_unchanged(self):
        for rel, digest in FROZEN.items():
            got = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
            self.assertEqual(got, digest, rel)


class SearchWiringTests(unittest.TestCase):
    def test_search_queries_are_per_side_and_intersection_is_marked(self):
        calls: list[tuple[str, str]] = []

        def search_global(query: str, count: int = 5):
            calls.append(("global", query))
            if "P-256" in query or "谷歌" in query:
                return {
                    "items": [
                        {
                            "title": "谷歌淘汰 P-256",
                            "url": "https://only-a.example/1",
                            "snippet": "证书迁移",
                        },
                        {
                            "title": "同一篇提到两侧",
                            "url": "https://both.example/2",
                            "snippet": "谷歌淘汰 P-256 之后比特币跌破43000",
                        },
                    ]
                }
            return {
                "items": [
                    {
                        "title": "比特币跌破43000",
                        "url": "https://only-b.example/3",
                        "snippet": "价格创新低",
                    }
                ]
            }

        def search_zhihu(query: str, count: int = 5):
            calls.append(("zhihu", query))
            return {"items": []}

        row = {
            "title_a": TITLE_A,
            "title_b": TITLE_B,
            "entities_a": ["谷歌", "P-256"],
            "entities_b": ["比特币"],
            "markers_a": ["谷歌", "P-256"],
            "markers_b": ["比特币", "43000"],
            "external_evidence": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            rows, meta = pipeline.maybe_enrich_with_search(
                [row],
                enabled=True,
                max_total_searches=8,
                receipt_dir=Path(tmp),
                search_global=search_global,
                search_zhihu=search_zhihu,
            )
        banned = f"{TITLE_A[:18]} {TITLE_B[:18]}"
        self.assertTrue(calls)
        for _kind, query in calls:
            self.assertNotEqual(query, banned)
            self.assertNotIn(banned, query)
            self.assertFalse(TITLE_A[:12] in query and TITLE_B[:12] in query)
        kinds = {kind for kind, _query in calls}
        self.assertIn("global", kinds)
        queries = {query for _kind, query in calls}
        self.assertTrue(any("P-256" in query or "谷歌" in query for query in queries))
        self.assertTrue(any("43000" in query or "比特币" in query for query in queries))
        evidence = rows[0]["external_evidence"]
        both = [hit for hit in evidence if hit.get("mentions_both")]
        self.assertEqual([hit["url"] for hit in both], ["https://both.example/2"])
        self.assertEqual(meta["query_mode"], "separate_sides")
        self.assertGreater(meta["searches_used"], 0)

    def test_disabled_search_does_not_call_cli(self):
        def boom(*_args, **_kwargs):
            raise AssertionError("search must not run")

        original_global = cli_runner.search_global
        original_zhihu = cli_runner.search_zhihu
        cli_runner.search_global = boom
        cli_runner.search_zhihu = boom
        try:
            rows, meta = pipeline.maybe_enrich_with_search(
                [{"title_a": TITLE_A, "title_b": TITLE_B, "external_evidence": []}],
                enabled=False,
                max_total_searches=4,
                receipt_dir=Path("/tmp/underline-should-not-be-created"),
                search_global=boom,
                search_zhihu=boom,
            )
        finally:
            cli_runner.search_global = original_global
            cli_runner.search_zhihu = original_zhihu
        self.assertEqual(meta["searches_used"], 0)
        self.assertEqual(rows[0]["external_evidence"], [])


class GraphValidatorTests(unittest.TestCase):
    def test_speculative_stays_folded_and_unvalidated_corroborated_is_downgraded(self):
        entities = {"snapshot_at": "t", "items": []}
        payload = {
            "judgments": [
                {
                    "id_a": "1",
                    "id_b": "2",
                    "judgment": {
                        "relation": "related_topic",
                        "confidence": "speculative",
                        "rationale": "弱相似",
                        "evidence_quotes": ["原句"],
                        "validated": True,
                    },
                },
                {
                    "id_a": "3",
                    "id_b": "4",
                    "judgment": {
                        "relation": "same_underlying_event",
                        "confidence": "corroborated",
                        "rationale": "没有走校验",
                        "evidence_quotes": ["原句"],
                    },
                },
            ]
        }
        graph = pipeline.build_graph(entities, payload)
        self.assertEqual(graph["ui_hints"]["fold_confidence"], ["speculative"])
        by_pair = {(edge["from"], edge["to"]): edge for edge in graph["edges"]}
        self.assertEqual(by_pair[("1", "2")]["confidence"], "speculative")
        self.assertEqual(by_pair[("3", "4")]["confidence"], "consistent")

    def test_validated_corroborated_is_kept(self):
        graph = pipeline.build_graph(
            {"items": []},
            {
                "judgments": [
                    {
                        "id_a": "a",
                        "id_b": "b",
                        "judgment": {
                            "relation": "same_underlying_event",
                            "confidence": "corroborated",
                            "rationale": "两源同一文本提到两侧，且无相反证据。",
                            "evidence_quotes": ["原句"],
                            "validated": True,
                            "evidence_note": "checked",
                        },
                    }
                ]
            },
        )
        self.assertEqual(graph["edges"][0]["confidence"], "corroborated")

    def test_none_relation_is_not_an_edge(self):
        graph = pipeline.build_graph(
            {"items": []},
            {
                "judgments": [
                    {
                        "id_a": "a",
                        "id_b": "b",
                        "judgment": {
                            "relation": "none",
                            "relation_label": "无关联",
                            "confidence": "speculative",
                            "rationale": "无支持",
                            "evidence_quotes": [],
                            "validated": True,
                        },
                    }
                ]
            },
        )
        self.assertEqual(graph["edges"], [])


class FixturePipelineTests(unittest.TestCase):
    def test_fixture_run_does_not_search_or_touch_demo_graph(self):
        def boom(*_args, **_kwargs):
            raise AssertionError("live search or hot list must not run")

        original = {
            "search_global": cli_runner.search_global,
            "search_zhihu": cli_runner.search_zhihu,
            "hot": cli_runner.hot,
            "run_cli": cli_runner.run_cli,
        }
        cli_runner.search_global = boom
        cli_runner.search_zhihu = boom
        cli_runner.hot = boom
        cli_runner.run_cli = boom
        before = {rel: hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() for rel in FROZEN}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                result = pipeline.run_pipeline(
                    source="fixture",
                    out_dir=Path(tmp),
                    today_js=None,
                    fixture_path=ROOT / "web/data/today/fixtures/hot_snapshot_fixture.json",
                    enable_search=True,
                    judge_client=None,
                    search_global=boom,
                    search_zhihu=boom,
                )
                self.assertTrue((Path(tmp) / "graph.json").is_file())
                self.assertFalse((Path(tmp) / "search_receipts").exists())
        finally:
            cli_runner.search_global = original["search_global"]
            cli_runner.search_zhihu = original["search_zhihu"]
            cli_runner.hot = original["hot"]
            cli_runner.run_cli = original["run_cli"]
        meta = result["meta"]
        self.assertEqual(meta["search_meta"]["note"], "fixture mode refuses live search")
        self.assertEqual(meta["search_meta"]["searches_used"], 0)
        self.assertIn("fallback_no_model", meta["judge_paths"])
        self.assertNotIn("model", meta["judge_paths"])
        for edge in result["graph"]["edges"]:
            self.assertNotEqual(edge["confidence"], "corroborated")
        self.assertEqual(result["graph"]["ui_hints"]["fold_confidence"], ["speculative"])
        after = {rel: hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() for rel in FROZEN}
        self.assertEqual(before, after)

    def test_refuses_contest_graph_data_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                pipeline.assert_safe_paths(Path(tmp), Path(tmp) / "graph_data.js")


if __name__ == "__main__":
    unittest.main()
