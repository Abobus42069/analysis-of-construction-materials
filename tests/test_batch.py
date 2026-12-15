import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import parser
from materials_pipeline.batch import add_arguments, run
from materials_pipeline.normative_search import (
    discover_candidates,
    infer_topics,
    rank_candidates,
    search_and_collect,
    select_candidates,
)


class SearchTests(unittest.TestCase):
    def test_foam_topic_requires_foam_name(self):
        from materials_pipeline.normative_search import infer_topics

        self.assertNotIn("foam", infer_topics("Монтажные перчатки"))
        self.assertIn("foam", infer_topics("Монтажные пены"))
        self.assertIn("insulation", infer_topics("Пенополистирол"))

    def test_discovery_only_follows_normative_cards_on_allowed_host(self):
        data = '<html><a href="/documents/regulatory/ast_gost_1/">ГОСТ 30244-94 Горючесть</a><a href="https://evil.org/documents/regulatory/ast_x/">ГОСТ 9999-99</a><a href="/catalog/material/">Other</a></html>'.encode()
        rows = discover_candidates(data, "https://nav.tn.ru/documents/regulatory/")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["designation"], "ГОСТ 30244-94")
        self.assertEqual(rows[0]["discovery_method"], "source_index_link")

    def test_explicit_reference_is_ranked_but_not_certified(self):
        items = [
            {
                "url": "a",
                "designation": "ГОСТ 1-2020",
                "document_type": "ГОСТ",
                "topics": ["construction"],
            },
            {
                "url": "b",
                "designation": "СП 50.13330.2024",
                "document_type": "СП",
                "topics": ["construction", "insulation"],
            },
        ]
        rows = rank_candidates(items, ["construction", "insulation"], ["ГОСТ 1-2020"])
        self.assertEqual(rows[0]["url"], "a")
        self.assertEqual(rows[0]["applicability"], "not_assessed")
        self.assertEqual(rows[0]["review_status"], "needs_review")

    def test_type_diversity_and_limits(self):
        rows = [
            {"document_type": "ГОСТ", "url": "a"},
            {"document_type": "ГОСТ", "url": "b"},
            {"document_type": "СП", "url": "c"},
            {"document_type": "СанПиН", "url": "d"},
        ]
        self.assertEqual([x["url"] for x in select_candidates(rows, 3)], ["a", "c", "d"])
        self.assertEqual(len(select_candidates(rows, 1)), 1)
        self.assertIn("foam", infer_topics("Монтажные пены"))

    def test_index_failure_is_reported_seed_fallback_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch(
                    "materials_pipeline.normative_search.download",
                    side_effect=OSError("unavailable"),
                ),
                patch(
                    "materials_pipeline.normative_search.collect_page",
                    return_value={"documents": [{"document_id": "doc"}], "errors": []},
                ),
            ):
                result = search_and_collect(
                    directory,
                    Path(directory) / "search.json",
                    "монтажные пены",
                    ["ГОСТ 99999-2099"],
                    max_documents=1,
                )
            self.assertTrue(result["search_errors"])
            self.assertTrue(result["errors"])
            self.assertEqual(len(result["documents"]), 1)
            self.assertIn("ГОСТ 99999-2099", result["unresolved_references"])
            self.assertTrue(
                any(x["discovery_method"] == "configured_topic_seed" for x in result["candidates"])
            )


class BatchTests(unittest.TestCase):
    def args(self, directory):
        return add_arguments(argparse.ArgumentParser()).parse_args(
            ["--out", directory, "--limit", "1"]
        )

    def test_default_entrypoint_dispatches_full_run(self):
        with patch("materials_pipeline.cli.main", return_value=0) as call:
            self.assertEqual(parser.main([]), 0)
        call.assert_called_once_with(["run"])

    def test_failure_does_not_stop_remaining_sources_or_export(self):
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch(
                    "materials_pipeline.batch.CatalogueCollector.collect",
                    autospec=True,
                    side_effect=OSError("manufacturer failed"),
                ),
                patch(
                    "materials_pipeline.batch.retailer_page",
                    return_value={"listings": [], "errors": [{"error": "HTTP 503"}]},
                ),
                patch(
                    "materials_pipeline.batch.search_and_collect",
                    return_value={"documents": [{"document_id": "ok"}], "errors": []},
                ) as search,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                result = run(self.args(directory))
            self.assertEqual(result["status"], "partial")
            materials = json.loads(Path(result["outputs"]["materials"]).read_text(encoding="utf8"))
            self.assertIn("manufacturer failed", materials["errors"][0]["error"])
            self.assertTrue(search.called)
            self.assertEqual(result["phases"]["nlp_export"]["status"], "complete")
            self.assertTrue(Path(result["outputs"]["nlp"]).exists())
            self.assertEqual(result["phases"]["manufacturer_documents"]["status"], "skipped")
            self.assertEqual(
                json.loads((Path(directory) / "latest.json").read_text())["run_id"],
                result["run_id"],
            )

    def test_category_scope_one_page_and_runs_do_not_share_failed_artifacts(self):
        calls = []

        def catalogue(collector):
            calls.append(collector.config)
            out = collector.config.out
            out.mkdir(parents=True, exist_ok=True)
            (out / "materials.json").write_text(
                json.dumps({"materials": [], "errors": []}), encoding="utf-8"
            )
            return 0

        with tempfile.TemporaryDirectory() as directory:
            with (
                patch(
                    "materials_pipeline.batch.CatalogueCollector.collect",
                    autospec=True,
                    side_effect=catalogue,
                ),
                patch("materials_pipeline.batch.retailer_page", return_value={"listings": 0}),
                patch(
                    "materials_pipeline.batch.search_and_collect",
                    return_value={"documents": [], "errors": []},
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                first = run(self.args(directory))
                second = run(self.args(directory))
            self.assertEqual(calls[0].max_pages, 1)
            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertNotEqual(first["outputs"]["corpus"], second["outputs"]["corpus"])

    def test_invalid_limits_are_rejected_before_collection(self):
        args = self.args("unused")
        args.norm_limit = 0
        with self.assertRaises(ValueError):
            run(args)
