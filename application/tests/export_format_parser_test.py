import csv
import io
import sys
import types
from pathlib import Path
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Provide lightweight package stub if optional heavy DB packages are absent locally
try:
    import sqlalchemy  # noqa: F401
except ImportError:
    if "application" not in sys.modules:
        app_mod = types.ModuleType("application")
        app_mod.__path__ = [str(REPO_ROOT / "application")]
        sys.modules["application"] = app_mod

from application.defs import cre_defs as defs
from application.utils.external_project_parsers.parsers import export_format_parser


class TestExportFormatParserNoneKeys(unittest.TestCase):
    def test_parse_export_format_ignores_none_and_empty_keys(self) -> None:
        rows = [
            {
                "CRE 0": "123-456|Access Control",
                "ASVS|name": "V1 Architecture",
                "ASVS|id": "1.1.1",
                None: ["extra column"],
                "": "trailing",
                "   ": "blank",
            },
            {
                "CRE 0": "234-567|Authentication",
                "ASVS|name": "V2 Authentication",
                "ASVS|id": "2.1.1",
                None: ["another extra"],
                "": "",
            },
        ]

        with mock.patch.object(export_format_parser.logger, "warning") as mock_warn:
            documents = export_format_parser.parse_export_format(rows)

        mock_warn.assert_called_once()
        self.assertNotIn("", documents)
        self.assertNotIn("   ", documents)
        self.assertNotIn(None, documents)

        cres = documents[defs.Credoctypes.CRE.value]
        self.assertEqual(len(cres), 2)
        self.assertEqual({cre.id for cre in cres}, {"123-456", "234-567"})

        asvs_docs = documents["ASVS"]
        self.assertEqual(len(asvs_docs), 2)
        self.assertEqual({doc.sectionID for doc in asvs_docs}, {"1.1.1", "2.1.1"})

    def test_parse_export_format_ignores_empty_standard_prefix(self) -> None:
        rows = [
            {
                "CRE 0": "123-456|Access Control",
                "|name": "Orphan",
                "|id": "9.9.9",
                "ASVS|name": "V1 Architecture",
                "ASVS|id": "1.1.1",
            }
        ]

        documents = export_format_parser.parse_export_format(rows)

        self.assertNotIn("", documents)
        self.assertIn("ASVS", documents)
        self.assertEqual(len(documents["ASVS"]), 1)

    def test_parse_export_format_only_invalid_keys_returns_empty_cres(self) -> None:
        rows = [{None: ["extra column"], "": "", "   ": "ignored"}]

        with mock.patch.object(export_format_parser.logger, "warning") as mock_warn:
            documents = export_format_parser.parse_export_format(rows)

        mock_warn.assert_called_once()
        self.assertEqual(documents, {defs.Credoctypes.CRE: []})

    def test_parse_export_format_from_csv_dictreader_with_extra_columns(self) -> None:
        csv_content = (
            "CRE 0,ASVS|name,ASVS|id,\n"
            "123-456|Access Control,V1 Architecture,1.1.1,,surplus_value\n"
        )
        rows = list(csv.DictReader(io.StringIO(csv_content)))
        self.assertIn(None, rows[0])
        self.assertIn("", rows[0])

        documents = export_format_parser.parse_export_format(rows)

        cres = documents[defs.Credoctypes.CRE.value]
        self.assertEqual(len(cres), 1)
        self.assertEqual(cres[0].id, "123-456")
        self.assertEqual(cres[0].name, "Access Control")
        self.assertEqual(len(documents["ASVS"]), 1)
        self.assertEqual(documents["ASVS"][0].sectionID, "1.1.1")


if __name__ == "__main__":
    unittest.main()
