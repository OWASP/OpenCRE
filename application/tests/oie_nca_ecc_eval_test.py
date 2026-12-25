import importlib.util
import tempfile
import unittest
from pathlib import Path

from application.utils import mapping_fixtures

ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "scripts" / "oie_owasp_eval"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"oie_eval_{name}", EVAL_DIR / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Synthetic text shaped like pypdf output of the ECC PDF (not NCA's wording):
# an overview table, page footers, a dotted subdomain header, a sub-control
# with dashes, and an appendix that repeats an old control id.
SAMPLE = """\
1-1 Example Strategy 1-2 Example Management
1-2
Example
1-1  Example Strategy
Objective
Some objective text.
Controls
1-1-1 The first control text
continues on the next line.
1-1-2 Second control with items: 1.1.2.1 First item.
 1
 Cybersecurity Governance 1
Essential Cybersecurity Controls
\ufee3\ufee0\ufee4\ufef4\ufea9-
14
Document classification: Public         TLP: White
1.1.2.2 Second item. 1-1-2-3 Third item.
1.2 Example Management With Dots
Objective
Text.
Controls
1-2-1 A management control.
Appendices
Appendix (C): List of Updates
Modification Control
1-2-2
Old wording of a removed control.
"""


class ParseEccTextTest(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = _load("build_nca_ecc_2_2024_eval")

    def test_splits_controls_and_drops_appendix(self) -> None:
        controls = self.mod.parse_ecc_text(SAMPLE)
        self.assertEqual(
            ["1-1-1", "1-1-2", "1-2-1"], [c["section_id"] for c in controls]
        )

    def test_body_keeps_sub_items_and_drops_page_noise(self) -> None:
        by_id = {c["section_id"]: c for c in self.mod.parse_ecc_text(SAMPLE)}
        self.assertEqual(
            "The first control text continues on the next line.", by_id["1-1-1"]["body"]
        )
        body = by_id["1-1-2"]["body"]
        self.assertIn("1.1.2.2 Second item.", body)
        self.assertIn("1-1-2-3 Third item.", body)
        for noise in (
            "Essential Cybersecurity Controls",
            "Document classification",
            "Governance",
        ):
            self.assertNotIn(noise, body)

    def test_subdomain_titles_prefer_body_headers(self) -> None:
        by_id = {c["section_id"]: c for c in self.mod.parse_ecc_text(SAMPLE)}
        self.assertEqual("Example Strategy", by_id["1-1-1"]["subdomain"])
        self.assertEqual("Example Management With Dots", by_id["1-2-1"]["subdomain"])

    def test_write_sources_adds_b2_identity_header(self) -> None:
        controls = self.mod.parse_ecc_text(SAMPLE)
        gold = [{"section_id": "1-1-1", "section": "1-1-1 Example Strategy"}]
        with tempfile.TemporaryDirectory() as tmp:
            stats = self.mod.write_sources(gold, controls, Path(tmp))
            text = (Path(tmp) / "1-1-1.txt").read_text(encoding="utf-8")
        self.assertEqual({"written": 1, "missing": []}, stats)
        self.assertTrue(text.startswith("Source: 1-1-1\nSection-ID: 1-1-1\n"))
        self.assertIn("Standard: NCA ECC-2:2024\n", text)
        self.assertIn("The first control text", text)


class NcaEccGoldTest(unittest.TestCase):
    def test_gold_covers_all_108_ecc_2_2024_controls(self) -> None:
        rows = mapping_fixtures.load_owasp_mapping_fixture("nca_ecc_2_2024")
        self.assertEqual(108, len(rows))
        domains = {r["section_id"].split("-")[0] for r in rows}
        self.assertEqual({"1", "2", "3", "4"}, domains)
        for row in rows:
            with self.subTest(section=row["section_id"]):
                self.assertRegex(row["section_id"], r"^[1-4]-\d{1,2}-\d{1,2}$")
                self.assertTrue(row["section"].startswith(row["section_id"] + " "))
                self.assertTrue(
                    row["hyperlink"].startswith(
                        "https://nca.gov.sa/en/regulatory-documents/"
                    )
                )
                self.assertEqual("provisional", row["gold_provenance"]["kind"])

    def test_harness_and_arm_are_registered(self) -> None:
        b2 = _load("run_b2_pr_mappings")
        harness = next(
            h for h in b2.HARNESSES if h.get("fixture_name") == "nca_ecc_2_2024"
        )
        self.assertTrue((ROOT / harness["prebuilt_sources"]).is_file())
        full = _load("run_full_pipeline")
        self.assertEqual(["nca_ecc_2_2024"], full.B2_ARMS["nca"])

    def test_control_text_is_not_committed(self) -> None:
        ignore = EVAL_DIR / "fixtures" / "b2_sources" / "nca_ecc_2_2024" / ".gitignore"
        self.assertIn("*", ignore.read_text(encoding="utf-8").splitlines())


if __name__ == "__main__":
    unittest.main()
