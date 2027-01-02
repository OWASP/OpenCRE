import importlib.util
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from application.utils import mapping_fixtures

ROOT = Path(__file__).resolve().parents[2]


def _load_run_b2() -> Any:
    path = ROOT / "scripts" / "oie_owasp_eval" / "run_b2_pr_mappings.py"
    spec = importlib.util.spec_from_file_location("oie_run_b2_pr_mappings", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestOieB2GoldLoader(unittest.TestCase):
    def test_shared_harnesses_load_from_mapping_fixtures(self) -> None:
        mod = _load_run_b2()
        shared = 0
        for harness in mod.HARNESSES:
            gold = mod.load_gold(harness)
            self.assertIsInstance(gold, list)
            self.assertGreater(len(gold), 0)
            if harness.get("local_gold"):
                continue
            shared += 1
            self.assertEqual(
                gold,
                mapping_fixtures.load_owasp_mapping_fixture(harness["fixture_name"]),
            )
        self.assertGreaterEqual(shared, 6)


class TestOieB2HarvesterLanggraphKwargs(unittest.TestCase):
    def test_inner_harvester_accepts_repos_yaml(self) -> None:
        """LangGraph always passes repos_yaml; B2 must not TypeError (mac arms)."""
        mod = _load_run_b2()
        captured = {}

        class _FakeResult:
            def to_json(self) -> str:
                return '{"ok": true}'

        def fake_pipeline(**kwargs):
            captured["fn"] = kwargs["run_harvester_fn"]
            return _FakeResult()

        hi = MagicMock(__tablename__="harvest_input")
        kq = MagicMock(__tablename__="knowledge_queue")
        dq = MagicMock(__tablename__="decision_queue")
        with patch(
            "application.utils.oie_orchestrator.run_oie_pipeline", fake_pipeline
        ), patch("application.cmd.cre_main.db_connect"), patch(
            "application.database.db.HarvestInput", hi
        ), patch(
            "application.database.db.KnowledgeQueueItem", kq
        ), patch(
            "application.database.db.DecisionQueueItem", dq
        ), patch(
            "application.sqla"
        ) as sqla:
            sqla.session.query.return_value.delete.return_value = 0
            mod.run_pipeline("rid-test", "sqlite://", keep_all_knowledge=False)

        fn = captured["fn"]
        # Same kwargs langgraph_pipeline._run_a forwards — must not TypeError.
        summary = fn(
            MagicMock(),
            "rid-test",
            dry_run=True,
            sync_repos=False,
            repos_yaml="/tmp/repos.yaml",
            max_repos=3,
        )
        self.assertEqual(summary.run_id, "rid-test")


class TestOieB2SourceIdentityPrefix(unittest.TestCase):
    def test_k8s_years_emit_standard_and_version(self) -> None:
        mod = _load_run_b2()
        h22 = next(
            h
            for h in mod.HARNESSES
            if h.get("fixture_name") == "owasp_kubernetes_top10_2022"
        )
        h25 = next(
            h
            for h in mod.HARNESSES
            if h.get("fixture_name") == "owasp_kubernetes_top10_2025"
        )
        self.assertEqual(mod.harness_year(h22), 2022)
        self.assertEqual(mod.harness_year(h25), 2025)
        row = {"section_id": "K06", "section": "Broken Authentication Mechanisms"}
        prefix = mod.source_identity_prefix(row, h22)
        self.assertIn("Standard: OWASP Kubernetes Top 10 2022", prefix)
        self.assertIn("Version: 2022", prefix)
        self.assertIn("Section-ID: K06", prefix)
        # Version before narrative so year_from_text does not pick body years.
        self.assertLess(prefix.index("Version:"), prefix.index("Section-ID:"))

    def test_strip_and_rewrite_keeps_body(self) -> None:
        mod = _load_run_b2()
        harness = {
            "label": "OWASP Kubernetes Top 10 2025",
            "fixture_name": "owasp_kubernetes_top10_2025",
        }
        row = {"section_id": "K01", "section": "Insecure Workload Configurations"}
        old = "Source: K01\nSection: Insecure Workload Configurations\nSection-ID: K01\n\nBODY\n"
        body = mod.strip_source_identity_prefix(old)
        self.assertEqual(body.strip(), "BODY")
        rewritten = mod.source_identity_prefix(row, harness) + body
        self.assertTrue(rewritten.startswith("Standard:"))
        self.assertIn("Version: 2025", rewritten)
        self.assertIn("BODY", rewritten)


class TestOieB2CacheOnlySourceErrors(unittest.TestCase):
    def test_unrelated_fetch_failure_does_not_mark_cache_only_error(self) -> None:
        mod = _load_run_b2()
        pinned = mod.D3FEND_HARNESS
        remote = next(
            h for h in mod.HARNESSES if h["fixture_name"] == "owasp_top10_2025"
        )
        row = {"section_id": "S1", "hyperlink": "https://example.invalid"}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / mod.source_stem(pinned)
            dest.mkdir()
            source = dest / "S1.txt"
            source.write_text("Body " * 100)
            with patch.object(mod, "SOURCES_DIR", root), patch.object(
                mod, "load_gold", return_value=[row]
            ), patch.object(
                mod, "fetch_row_source", side_effect=OSError("fetch failed")
            ) as fetch:
                report = mod.ensure_sources([pinned, remote])
                self.assertEqual(report["files"], 1)
                self.assertEqual(len(report["errors"]), 1)
                self.assertEqual(report["cache_only_errors"], [])
                fetch.assert_called_once_with(row, remote)
                source.unlink()
                report = mod.ensure_sources([pinned, remote])
                self.assertEqual(len(report["errors"]), 2)
                self.assertEqual(len(report["cache_only_errors"]), 1)
                self.assertIn("d3fend.json:S1", report["cache_only_errors"][0])


class TestD3fendNoMatchEvaluation(unittest.TestCase):
    def test_reviewed_empty_labels_are_opt_in_and_leave_gold_unchanged(self) -> None:
        mod = _load_run_b2()
        harness = mod.D3FEND_HARNESS
        with_negatives = {**harness, "include_no_match": True}
        self.assertEqual(len(mod.load_gold(harness)), 21)
        self.assertEqual(len(mod.load_gold(with_negatives)), 21)
        self.assertEqual(len(mod.load_source_rows(harness)), 21)
        self.assertEqual(len(mod.load_source_rows(with_negatives)), 30)
        self.assertEqual(len(mod.reviewed_no_match_rows(with_negatives)), 9)
        with patch.object(
            mod, "fetch_row_source", side_effect=AssertionError("unexpected fetch")
        ):
            report = mod.ensure_sources([with_negatives])
        self.assertEqual(report["files"], 30)
        self.assertEqual(report["cache_only_errors"], [])

    def test_no_match_auto_link_review_missing_and_malformed_denominator(self) -> None:
        mod = _load_run_b2()
        rows = [
            {"section_id": x, "split": "heldout"}
            for x in ("A", "B", "C", "D", "E", "F")
        ]

        def harvested(sid: str, cid: str) -> SimpleNamespace:
            return SimpleNamespace(
                artifact_id=f"art:B2/d3fend:{sid}", payload={"chunk_id": cid}
            )

        def decision(
            sid: str, cid: str, status: str, envelope: dict[str, Any]
        ) -> SimpleNamespace:
            return SimpleNamespace(
                artifact_id=f"art:B2/d3fend:{sid}",
                chunk_id=cid,
                status=status,
                envelope=envelope,
            )

        linked = {"status": "linked", "links": [{"cre_id": "001"}]}
        review = {"status": "review_required", "suggested_links": [{"cre_id": "002"}]}
        harvest = [
            harvested("A", "a1"),
            harvested("A", "a2"),  # false-link even if partial
            harvested("B", "b1"),
            harvested("B", "b2"),  # all reviewed
            harvested("C", "c1"),
            harvested("C", "c2"),  # a missing/noise chunk
            harvested("D", "d1"),  # C error or never processed
            # E: no harvest
            harvested("F", "f1"),  # malformed status/envelope
        ]
        decisions = [
            decision("A", "a1", "linked", linked),
            decision("B", "b1", "review_required", review),
            decision("B", "b2", "review_required", review),
            decision("C", "c1", "review_required", review),
            decision("F", "f1", "linked", {"status": "linked", "links": []}),
            decision(
                "E", "orphan", "linked", linked
            ),  # neither a harvest nor a valid link to expected input
        ]
        result = mod.score_no_match_cases(rows, harvest, decisions)
        self.assertEqual(result["total_reviewed_no_match"], 6)
        self.assertEqual(result["false_auto_link"], 1)
        self.assertEqual(result["review_only"], 1)
        self.assertEqual(result["unaligned"], 4)
        self.assertEqual(
            [d["outcome"] for d in result["details"]],
            [
                "false_auto_link",
                "review_only",
                "unaligned",
                "unaligned",
                "unaligned",
                "unaligned",
            ],
        )
        self.assertEqual(result["details"][0]["unresolved_chunks"], 1)

    def test_no_match_malformed_harvest_never_counts_as_review_only(self) -> None:
        mod = _load_run_b2()
        rows = [{"section_id": "A", "split": "heldout"}]
        artifact = "art:B2/d3fend:A"
        harvest = [
            SimpleNamespace(artifact_id=artifact, payload={"chunk_id": "c1"}),
            SimpleNamespace(artifact_id=artifact, payload={}),
        ]
        decisions = [
            SimpleNamespace(
                artifact_id=artifact,
                chunk_id="c1",
                status="review_required",
                envelope={"status": "review_required"},
            ),
        ]
        result = mod.score_no_match_cases(rows, harvest, decisions)
        self.assertEqual(result["review_only"], 0)
        self.assertEqual(result["unaligned"], 1)
        self.assertEqual(result["details"][0]["unresolved_chunks"], 1)
