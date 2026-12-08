from cre_logging import get_logger

logger = get_logger(__name__)

import os
import tempfile
import unittest
from collections import namedtuple
from unittest.mock import patch

from application import create_app, sqla  # type: ignore
from application.database import db
from application.defs import cre_defs as defs
from application.utils.external_project_parsers.parsers import misc_tools_parser
from application.prompt_client.prompt_client import PromptHandler


class TestMiscToolsParser(unittest.TestCase):
    def tearDown(self) -> None:
        self.app_context.pop()

    def setUp(self) -> None:
        self.app = create_app(mode="test")
        self.app_context = self.app.app_context()
        self.app_context.push()
        sqla.create_all()
        self.collection = db.Node_collection()

    @patch("application.database.db.dbCREfromCRE")
    @patch("application.database.db.Node_collection.get_CREs")
    @patch("application.utils.git.clone")
    def test_document_todict(
        self,
        mocked_clone,
        mocked_get_cres,
        mocked_dbCREfromCRE,
    ) -> None:
        Repo = namedtuple("Repo", ["working_dir", "url"])
        repo = Repo(working_dir=tempfile.mkdtemp(), url="")

        cre = defs.CRE(id="223-780", name="test")
        dbcre = db.CRE(external_id=cre.id, name=cre.name)

        expected = defs.Tool(
            name="OWASP WrongSecrets",
            doctype=defs.Credoctypes.Tool,
            description="With this app, we have packed various ways of how to not store your secrets. These can help you to realize whether your secret management is ok. The challenge is to find all the different secrets by means of various tools and techniques. Can you solve all the 14 challenges?) -->",
            tags=[
                "family:guidance",
                "subtype:blog",
                "source:misc_tools",
                "audience:developer",
                "maturity:stable",
                "secrets",
                "training",
            ],
            hyperlink="https://example.com/foo/bar/project",
            tooltype=defs.ToolTypes.Training,
        ).add_link(defs.Link(document=cre, ltype=defs.LinkTypes.LinkedTo))
        tags = [expected.tooltype.value]
        tags.extend(expected.tags)

        mocked_clone.return_value = repo
        mocked_get_cres.return_value = [cre]
        mocked_dbCREfromCRE.return_value = dbcre

        readme_content = """<!-- CRE Link: [223-780](https://www.opencre.org/cre/223-780?register=true&type=tool&tool_type=training&tags=secrets,training&description=With%20this%20app%2C%20we%20have%20packed%20various%20ways%20of%20how%20to%20not%20store%20your%20secrets.%20These%20can%20help%20you%20to%20realize%20whether%20your%20secret%20management%20is%20ok.%20The%20challenge%20is%20to%20find%20all%20the%20different%20secrets%20by%20means%20of%20various%20tools%20and%20techniques.%20Can%20you%20solve%20all%20the%2014%20challenges%3F) -->
# OWASP WrongSecrets [![Tweet](https://img.shields.io/twitter/url/http/shields.io.svg?style=social)](https://twitter.com/intent/tweet?text=Want%20to%20dive%20into%20secrets%20management%20and%20do%20some%20hunting?%20try%20this&url=https://github.com/commjoen/wrongsecrets&hashtags=secretsmanagement,secrets,hunting,p0wnableapp,OWASP,WrongSecrets)
"""
        with open(os.path.join(repo.working_dir, "README.md"), "w") as rdm:
            rdm.write(readme_content)

        collection = db.Node_collection()
        entries = misc_tools_parser.MiscTools().parse(
            cache=collection, ph=PromptHandler(database=self.collection)
        )
        for name, tools in entries.results.items():
            self.assertEqual(name, "OWASP WrongSecrets")
            self.assertEqual(len(tools), 1)
            self.assertCountEqual(expected.todict(), tools[0].todict())
            self.maxDiff = None
            mocked_get_cres.assert_called_with(external_id=cre.id)

    @patch("application.database.db.Node_collection.get_CREs")
    @patch("application.utils.git.clone")
    def test_parse_tool_optional_query_params_defaults(
        self,
        mocked_clone,
        mocked_get_cres,
    ) -> None:
        cre = defs.CRE(id="223-780", name="test")
        mocked_get_cres.return_value = [cre]

        Repo = namedtuple("Repo", ["working_dir", "url"])
        with tempfile.TemporaryDirectory() as tmpdir:
            mocked_clone.return_value = Repo(working_dir=tmpdir, url="")
            readme_content = (
                "<!-- CRE Link: [223-780](https://www.opencre.org/cre/223-780?register=true) -->\n"
                "# Minimal Security Tool\n"
            )
            with open(os.path.join(tmpdir, "README.md"), "w", encoding="utf-8") as rdm:
                rdm.write(readme_content)

            tools = misc_tools_parser.MiscTools().parse_tool(
                tool_repo="https://github.com/example/minimal-tool.git",
                cache=self.collection,
            )

        self.assertEqual(len(tools), 1)
        tool = tools[0]
        self.assertEqual(tool.name, "Minimal Security Tool")
        self.assertEqual(tool.tooltype, defs.ToolTypes.Unknown)
        self.assertEqual(tool.description, "")
        self.assertEqual(
            tool.tags,
            [
                "family:guidance",
                "subtype:blog",
                "audience:developer",
                "maturity:stable",
                "source:misc_tools",
            ],
        )
        self.assertEqual(tool.hyperlink, "https://github.com/example/minimal-tool")
        self.assertEqual(len(tool.links), 1)
        self.assertEqual(tool.links[0].document.id, "223-780")
        mocked_get_cres.assert_called_once_with(external_id="223-780")
