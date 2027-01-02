from cre_logging import get_logger

logger = get_logger(__name__)

import hashlib
import json
import re
import unittest
from pathlib import Path

from application.utils import mapping_fixtures

EXPECTED_FIXTURES = {
    "d3fend.json",
    "nist_800_53_v5.json",
    "owasp_aisvs_1_0.json",
    "owasp_api_top10_2023.json",
    "owasp_asvs_5_0_provisional.json",
    "owasp_cheatsheets_supplement.json",
    "owasp_kubernetes_top10_2022.json",
    "owasp_kubernetes_top10_2025.json",
    "owasp_llm_top10_2025.json",
    "owasp_top10_2025.json",
}
CRE_ID_PATTERN = re.compile(r"^\d{3}-\d{3}$")


class TestOwaspMappingFixtures(unittest.TestCase):
    def test_fixture_set_is_complete(self) -> None:
        self.assertEqual(
            set(mapping_fixtures.list_owasp_mapping_fixtures()), EXPECTED_FIXTURES
        )

    def test_load_all_returns_every_named_fixture(self) -> None:
        loaded = mapping_fixtures.load_all_owasp_mapping_fixtures()
        self.assertEqual(set(loaded), EXPECTED_FIXTURES)
        for filename, payload in loaded.items():
            with self.subTest(fixture=filename):
                self.assertIsInstance(payload, list)
                self.assertGreater(len(payload), 0)

    def test_load_accepts_stem_without_json_suffix(self) -> None:
        by_stem = mapping_fixtures.load_owasp_mapping_fixture("owasp_top10_2025")
        by_name = mapping_fixtures.load_owasp_mapping_fixture("owasp_top10_2025.json")
        self.assertEqual(by_stem, by_name)

    def test_load_unknown_fixture_raises(self) -> None:
        with self.assertRaises(FileNotFoundError) as ctx:
            mapping_fixtures.load_owasp_mapping_fixture("not_a_real_mapping")
        self.assertIn("not_a_real_mapping.json", str(ctx.exception))

    def test_asvs5_provisional_marks_gold_provenance(self) -> None:
        entries = mapping_fixtures.load_owasp_mapping_fixture(
            "owasp_asvs_5_0_provisional"
        )
        self.assertGreater(len(entries), 0)
        for entry in entries:
            prov = entry.get("gold_provenance")
            self.assertIsInstance(prov, dict)
            self.assertEqual(prov.get("kind"), "provisional")
            self.assertTrue(prov.get("source_v4_section_ids"))

    def test_llm_top10_uses_ai_topic_cres_not_classic(self) -> None:
        """LLM gold must target AI-topic CREs (hub LLM Links / AI Exchange), not classic web CREs."""
        entries = mapping_fixtures.load_owasp_mapping_fixture("owasp_llm_top10_2025")
        self.assertEqual(10, len(entries))
        classic_leak = {
            "161-451",
            "760-764",
            "126-668",
            "227-045",
            "613-285",
            "613-287",
            "307-507",
            "064-808",
            "117-371",
            "650-560",
            "538-770",
            "141-555",
            "267-031",
            "623-550",
        }
        hub_ai = {
            "012-625",
            "686-110",
            "034-540",
            "044-202",
            "077-772",
            "701-654",
            "020-540",
            "615-663",
            "867-642",
            "780-757",
            "230-318",
        }
        for entry in entries:
            with self.subTest(section=entry["section_id"]):
                cre_ids = set(entry["cre_ids"])
                self.assertTrue(cre_ids)
                self.assertFalse(cre_ids & classic_leak)
                prov = entry.get("gold_provenance") or {}
                self.assertIn(prov.get("kind"), {"hub", "provisional"})
        # Prompt injection must be the AI hub CREs shared with AI Exchange
        llm01 = next(e for e in entries if e["section_id"] == "LLM01")
        self.assertEqual(set(llm01["cre_ids"]), {"012-625", "686-110"})
        self.assertTrue(set(llm01["cre_ids"]) <= hub_ai)

    def test_d3fend_evaluation_fixture_has_source_and_split(self) -> None:
        rows = mapping_fixtures.load_owasp_mapping_fixture("d3fend")
        self.assertTrue(rows)
        splits = set()
        for row in rows:
            provenance = row["gold_provenance"]
            self.assertEqual("manual_review", provenance["kind"])
            self.assertRegex(provenance["source_sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(row["cre_ids"])
            splits.add(provenance["split"])
        self.assertEqual({"development", "heldout"}, splits)

    def test_d3fend_review_manifest_matches_gold_and_source_cache(self) -> None:
        root = Path(__file__).resolve().parents[2]
        fixtures = root / "scripts" / "oie_owasp_eval" / "fixtures"
        manifest = json.loads((fixtures / "b2_review" / "d3fend.json").read_text())
        rows = manifest["rows"]
        gold = {
            row["section_id"]: row
            for row in mapping_fixtures.load_owasp_mapping_fixture("d3fend")
        }
        self.assertEqual(len(rows), len({row["section_id"] for row in rows}))
        self.assertEqual(
            set(gold),
            {row["section_id"] for row in rows if row["status"] == "reviewed_match"},
        )
        for split, matches, no_matches in (
            ("development", 6, 3),
            ("heldout", 15, 6),
        ):
            self.assertEqual(
                sum(
                    r["split"] == split and r["status"] == "reviewed_match"
                    for r in rows
                ),
                matches,
            )
            self.assertEqual(
                sum(
                    r["split"] == split and r["status"] == "reviewed_no_match"
                    for r in rows
                ),
                no_matches,
            )
        self.assertEqual(
            sum(r["status"] == "deferred_incomplete_source" for r in rows), 2
        )
        for row in rows:
            sid = row["section_id"]
            source = fixtures / "b2_sources" / "d3fend" / f"{sid}.txt"
            with self.subTest(section=sid):
                if row["status"] == "deferred_incomplete_source":
                    self.assertIsNone(row["reviewed_cre_ids"])
                    self.assertFalse(source.exists())
                    continue
                raw = source.read_text()
                # B2 metadata header is generated; verify the original body.
                lines = raw.splitlines()
                while lines and (
                    not lines[0]
                    or re.match(
                        r"^(Standard|Version|Source|Section-ID|Section)\s*:", lines[0]
                    )
                ):
                    lines.pop(0)
                body = "\n".join(lines) + "\n"
                self.assertEqual(
                    row["source_sha256"], hashlib.sha256(body.encode()).hexdigest()
                )
                if row["status"] == "reviewed_no_match":
                    self.assertEqual([], row["reviewed_cre_ids"])
                    self.assertNotIn(sid, gold)
                else:
                    self.assertEqual(gold[sid]["cre_ids"], row["reviewed_cre_ids"])
                    provenance = gold[sid]["gold_provenance"]
                    self.assertEqual(provenance["split"], row["split"])
                    self.assertEqual(provenance["source_sha256"], row["source_sha256"])
                    self.assertEqual(
                        provenance["source_ontology_commit"],
                        manifest["ontology_commit"],
                    )
                    if "review_record" in row:
                        snapshot = manifest["expanded_cre_catalogue_snapshot"]
                        self.assertEqual(
                            provenance["cre_catalogue_snapshot_sha256"],
                            snapshot["sha256"],
                        )
                        self.assertEqual(
                            provenance["public_graph_backup_sha256"],
                            snapshot["public_graph_backup_sha256"],
                        )
                        self.assertEqual(
                            provenance["staging_code_commit"],
                            snapshot["staging_code_commit"],
                        )
                    else:
                        self.assertEqual(
                            provenance["cre_catalogue_snapshot_commit"],
                            manifest["cre_catalogue_snapshot_commit"],
                        )

    def test_k8s_2025_uses_per_item_owasp_hyperlinks(self) -> None:
        # Data from #953 (Bornunique911): section pages, not the family homepage.
        entries = mapping_fixtures.load_owasp_mapping_fixture(
            "owasp_kubernetes_top10_2025"
        )
        self.assertEqual(10, len(entries))
        self.assertEqual("K01", entries[0]["section_id"])
        self.assertIn("/2025/en/src/K01-", entries[0]["hyperlink"])
        # Promoted Related-orphan CREs follow the original direct mappings.
        self.assertEqual(["233-748", "486-813"], entries[0]["cre_ids"][:2])

    def test_resolved_cre_ids_follow_fallback_when_own_ids_empty(self) -> None:
        by_id = {
            "K05": {"cre_ids": ["148-420"]},
            "K10": {
                "cre_ids": [],
                "fallback_section_ids": ["K05"],
            },
        }
        self.assertEqual(
            ["148-420"],
            mapping_fixtures.resolved_cre_ids(by_id["K10"], by_id),
        )

    def test_fixtures_have_expected_mapping_shape(self) -> None:
        loaded = mapping_fixtures.load_all_owasp_mapping_fixtures()
        for filename, payload in loaded.items():
            with self.subTest(fixture=filename):

                self.assertIsInstance(payload, list)
                self.assertGreater(len(payload), 0)

                known_section_ids = {
                    entry["section_id"]
                    for entry in payload
                    if "section_id" in entry and isinstance(entry["section_id"], str)
                }
                seen_section_ids: set[str] = set()

                for entry in payload:
                    self.assertIsInstance(entry, dict)
                    self.assertIsInstance(entry.get("section"), str)
                    self.assertTrue(entry["section"].strip())
                    self.assertIsInstance(entry.get("hyperlink"), str)
                    self.assertTrue(entry["hyperlink"].strip())
                    self.assertIn("cre_ids", entry)
                    self.assertIsInstance(entry["cre_ids"], list)
                    self.assertGreater(len(entry["cre_ids"]), 0)

                    if "section_id" in entry:
                        self.assertIsInstance(entry["section_id"], str)
                        self.assertTrue(entry["section_id"].strip())
                        self.assertNotIn(
                            entry["section_id"],
                            seen_section_ids,
                            msg=f"Duplicate section_id {entry['section_id']} in {filename}",
                        )
                        seen_section_ids.add(entry["section_id"])

                    if "fallback_section_ids" in entry:
                        self.assertIsInstance(entry["fallback_section_ids"], list)
                        self.assertGreater(len(entry["fallback_section_ids"]), 0)
                        for fallback_section_id in entry["fallback_section_ids"]:
                            self.assertIsInstance(fallback_section_id, str)
                            self.assertTrue(fallback_section_id.strip())
                            self.assertIn(
                                fallback_section_id,
                                known_section_ids,
                                msg=(
                                    f"Fallback section id {fallback_section_id} "
                                    f"in {filename} is not a known section_id"
                                ),
                            )

                    for cre_id in entry["cre_ids"]:
                        self.assertIsInstance(cre_id, str)
                        self.assertTrue(cre_id.strip())
                        self.assertRegex(cre_id, CRE_ID_PATTERN)
