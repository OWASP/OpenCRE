from cre_logging import get_logger

logger = get_logger(__name__)

import networkx as nx
from application.utils.gap_analysis import make_resources_key, make_subresources_key
import string
import random
import os
import tempfile
import unittest
from unittest import mock
from unittest.mock import patch
import uuid
from copy import copy, deepcopy
from typing import Any, Dict, List, Union
from flask import json as flask_json

import yaml
from application.tests.utils.data_gen import export_format_data
from application import create_app, sqla  # type: ignore
from application.database import db
from application.defs import cre_defs as defs


class TestDB(unittest.TestCase):
    def tearDown(self) -> None:
        sqla.session.remove()
        sqla.drop_all()
        self.app_context.pop()

    def setUp(self) -> None:
        self.app = create_app(mode="test")
        self.app_context = self.app.app_context()
        self.app_context.push()
        sqla.create_all()

        self.collection = db.Node_collection().with_graph()
        self.collection.graph.with_graph(
            graph=nx.DiGraph(), graph_data=[]
        )  # initialize the graph singleton for the tests to be unique

        collection = self.collection

        dbcre = collection.add_cre(
            defs.CRE(id="111-000", description="CREdesc", name="CREname")
        )
        self.dbcre = dbcre
        dbgroup = collection.add_cre(
            defs.CRE(id="111-001", description="Groupdesc", name="GroupName")
        )
        dbstandard = collection.add_node(
            defs.Standard(
                subsection="4.5.6",
                section="FooStand",
                name="BarStand",
                hyperlink="https://example.com",
                tags=["788-788", "b", "c"],
            )
        )

        collection.add_node(
            defs.Standard(
                subsection="4.5.6",
                section="Unlinked",
                name="Unlinked",
                hyperlink="https://example.com",
            )
        )

        collection.session.add(dbcre)
        collection.add_link(cre=dbcre, node=dbstandard, ltype=defs.LinkTypes.LinkedTo)
        collection.add_internal_link(
            lower=dbcre, higher=dbgroup, ltype=defs.LinkTypes.Contains
        )

        self.collection = collection

    def test_add_cre_preserves_metadata(self) -> None:
        """Round-trip nested metadata when adding a new CRE."""
        metadata = {"domain": "authentication", "details": {"levels": [1, 2]}}
        row = self.collection.add_cre(
            defs.CRE(id="123-456", name="Metadata round trip", metadata=metadata)
        )
        self.collection.session.expire_all()

        self.assertEqual(row.metadata_json, metadata)
        self.assertEqual(self.collection.get_cre_by_db_id(row.id).metadata, metadata)

    def test_add_cre_without_metadata(self) -> None:
        """Persist an empty metadata object when none is supplied."""
        row = self.collection.add_cre(defs.CRE(id="123-457", name="No metadata"))
        self.collection.session.expire_all()

        self.assertEqual(self.collection.get_cre_by_db_id(row.id).metadata, {})

    def test_add_cre_keeps_existing_metadata(self) -> None:
        """Keep stored metadata unchanged when an existing CRE is added again."""
        row = self.collection.add_cre(defs.CRE(id="123-458", name="Existing metadata"))
        row.metadata_json = {"source": "original"}
        self.collection.session.commit()

        updated = self.collection.add_cre(
            defs.CRE(
                id="123-458", name="Existing metadata", metadata={"source": "incoming"}
            )
        )
        self.collection.session.expire_all()

        self.assertEqual(updated.id, row.id)
        self.assertEqual(updated.metadata_json, {"source": "original"})

    def test_get_by_tags(self) -> None:
        """
        Given: A CRE with no links and a combination of possible tags:
                    "tag1,dash-2,underscore_3,space 4,co_mb-ination%5"
               A Standard with no links and a combination of possible tags
                    "tag1, dots.5.5, space 6 , several spaces and newline          7        \n"
               some limited overlap between the tag-sets
        Expect:
               The CRE to be returned when searching for "tag-2" and for ["tag1","underscore_3"]
               The Standard to be returned when searching for "space 6" and ["dots.5.5", "space 6"]
               Both to be returned when searching for "space" and "tag1"
        """

        dbcre = db.CRE(
            description="tagCREdesc1",
            name="tagCREname1",
            tags="tag1,dash-2,underscore_3,space 4,co_mb-ination%5",
            external_id="111-111",
        )
        cre = db.CREfromDB(dbcre)
        cre.id = "111-111"
        dbstandard = db.Node(
            subsection="4.5.6.7",
            section="tagsstand",
            name="tagsstand",
            link="https://example.com",
            version="",
            tags="tag1, dots.5.5, space 6 , several spaces and newline          7        \n",
            ntype=defs.Standard.__name__,
        )
        standard = db.nodeFromDB(dbstandard)
        self.collection.session.add(dbcre)
        self.collection.session.add(dbstandard)
        self.collection.session.commit()

        self.maxDiff = None
        self.assertEqual(self.collection.get_by_tags(["dash-2"]), [cre])
        self.assertEqual(self.collection.get_by_tags(["tag1", "underscore_3"]), [cre])
        self.assertEqual(self.collection.get_by_tags(["space 6"]), [standard])
        self.assertEqual(
            self.collection.get_by_tags(["dots.5.5", "space 6"]), [standard]
        )

        self.assertCountEqual([cre, standard], self.collection.get_by_tags(["space"]))
        self.assertCountEqual(
            [cre, standard], self.collection.get_by_tags(["space", "tag1"])
        )
        self.assertCountEqual(self.collection.get_by_tags(["tag1"]), [cre, standard])

        self.assertEqual(self.collection.get_by_tags([]), [])
        self.assertEqual(self.collection.get_by_tags(["this should not be a tag"]), [])

    @patch("application.database.db.logger")
    def test_get_by_tags_empty_nodes_regression(self, mock_logger) -> None:
        """
        Simulate get_nodes returning an empty list to test the error path in get_by_tags.
        See PR #837 regression fix.
        """
        dbstandard = db.Node(
            section="regression_section",
            name="regression_name",
            tags="regression_tag",
            ntype=defs.Standard.__name__,
        )
        self.collection.session.add(dbstandard)
        self.collection.session.commit()

        with patch.object(
            self.collection, "get_nodes", return_value=[]
        ) as mock_get_nodes:
            res = self.collection.get_by_tags(["regression_tag"])
            self.assertEqual(res, [])

            mock_get_nodes.assert_called_once_with(
                name=dbstandard.name,
                section=dbstandard.section,
                subsection=dbstandard.subsection,
                version=dbstandard.version,
                link=dbstandard.link,
                ntype=dbstandard.ntype,
                sectionID=dbstandard.section_id,
            )

            mock_logger.fatal.assert_called_once_with(
                "get_nodes() returned no documents for Node %s:%s:%s that exists, BUG!"
                % (dbstandard.name, dbstandard.section, dbstandard.section_id)
            )

    def test_get_standards_names(self) -> None:
        result = self.collection.get_node_names()
        expected = [("Standard", "BarStand"), ("Standard", "Unlinked")]
        self.assertEqual(expected, result)

    def test_get_max_internal_connections(self) -> None:
        self.assertEqual(self.collection.get_max_internal_connections(), 1)

        dbcrelo = db.CRE(name="internal connections test lo", description="ictlo")
        dbcrehi = db.CRE(name="internal connections test hi", description="icthi")
        self.collection.session.add(dbcrelo)
        self.collection.session.add(dbcrehi)
        self.collection.session.commit()
        for i in range(0, 100):
            dbcre = db.CRE(name=str(i) + " name", description=str(i) + " desc")
            self.collection.session.add(dbcre)
            self.collection.session.commit()

            # 1 low level cre to multiple groups
            self.collection.session.add(
                db.InternalLinks(group=dbcre.id, cre=dbcrelo.id)
            )

            # 1 hi level cre to multiple low level
            self.collection.session.add(
                db.InternalLinks(group=dbcrehi.id, cre=dbcre.id)
            )

            self.collection.session.commit()

        result = self.collection.get_max_internal_connections()
        self.assertEqual(result, 100)

    def test_export(self) -> None:
        """
        Given:
            A CRE "CREname" that links to a CRE "GroupName" and a Standard "BarStand"
        Expect:
            2 documents on disk, one for "CREname"
            with a link to "BarStand" and "GroupName" and one for "GroupName" with a link to "CREName"
        """
        loc = tempfile.mkdtemp()
        self.collection = db.Node_collection().with_graph()
        collection = self.collection
        code0 = defs.Code(name="co0")
        code1 = defs.Code(name="co1")
        tool0 = defs.Tool(name="t0", tooltype=defs.ToolTypes.Unknown)
        dbstandard = collection.add_node(
            defs.Standard(
                subsection="4.5.6",
                section="FooStand",
                sectionID="123-123",
                name="BarStand",
                hyperlink="https://example.com",
                tags=["788-788", "b", "c"],
            )
        )

        collection.add_node(
            defs.Standard(
                subsection="4.5.6",
                section="Unlinked",
                sectionID="Unlinked",
                name="Unlinked",
                hyperlink="https://example.com",
            )
        )
        self.collection.add_link(
            self.dbcre, self.collection.add_node(code0), ltype=defs.LinkTypes.LinkedTo
        )
        self.collection.add_node(code1)
        self.collection.add_node(tool0)

        expected = [
            defs.CRE(
                id="111-001",
                description="Groupdesc",
                name="GroupName",
                links=[
                    defs.Link(
                        document=defs.CRE(
                            id="111-000", description="CREdesc", name="CREname"
                        ),
                        ltype=defs.LinkTypes.Contains,
                    )
                ],
            ),
            defs.CRE(
                id="111-000",
                description="CREdesc",
                name="CREname",
                links=[
                    defs.Link(
                        document=defs.CRE(
                            id="112-001", description="Groupdesc", name="GroupName"
                        ),
                        ltype=defs.LinkTypes.Contains,
                    ),
                    defs.Link(
                        document=defs.Standard(
                            name="BarStand",
                            section="FooStand",
                            sectionID="456",
                            subsection="4.5.6",
                            hyperlink="https://example.com",
                            tags=["788-788", "b", "c"],
                        ),
                        ltype=defs.LinkTypes.LinkedTo,
                    ),
                    defs.Link(
                        document=defs.Code(name="co0"), ltype=defs.LinkTypes.LinkedTo
                    ),
                ],
            ),
            defs.Standard(
                subsection="4.5.6",
                section="Unlinked",
                name="Unlinked",
                sectionID="Unlinked",
                hyperlink="https://example.com",
            ),
            defs.Tool(name="t0", tooltype=defs.ToolTypes.Unknown),
            defs.Code(name="co1"),
        ]
        self.collection.export(loc)

        # load yamls from loc, parse,
        #  ensure yaml1 is result[0].todict and
        #  yaml2 is expected[1].todict
        group = expected[0].todict()
        cre = expected[1].todict()
        groupname = (
            expected[0]
            .id.replace("/", "-")
            .replace(" ", "_")
            .replace('"', "")
            .replace("'", "")
            + ".yaml"
        )
        with open(os.path.join(loc, groupname), "r") as f:
            doc = yaml.safe_load(f)
            self.assertDictEqual(group, doc)

        crename = (
            expected[1]
            .id.replace("/", "-")
            .replace(" ", "_")
            .replace('"', "")
            .replace("'", "")
            + ".yaml"
        )
        self.maxDiff = None
        with open(os.path.join(loc, crename), "r") as f:
            doc = yaml.safe_load(f)
            self.assertCountEqual(cre, doc)

    def test_export_filenames_are_safe(self) -> None:
        loc = tempfile.mkdtemp()
        collection = db.Node_collection().with_graph()
        collection.add_node(
            defs.Standard(
                name="A01:2021",
                section="Broken Access Control",
                sectionID="A01:2021",
                hyperlink="https://example.com/a01",
            )
        )
        collection.export(loc)
        reserved = set('<>:"/\\|?*')
        for name in os.listdir(loc):
            self.assertFalse(
                reserved & set(name),
                f"exported filename contains a reserved character: {name}",
            )

    def test_StandardFromDB(self) -> None:
        expected = defs.Standard(
            name="foo",
            section="bar",
            sectionID="213",
            subsection="foobar",
            hyperlink="https://example.com/foo/bar",
            version="1.1.1",
        )
        self.assertEqual(
            expected,
            db.nodeFromDB(
                db.Node(
                    name="foo",
                    section="bar",
                    subsection="foobar",
                    link="https://example.com/foo/bar",
                    version="1.1.1",
                    section_id="213",
                    ntype=defs.Standard.__name__,
                )
            ),
        )

    def test_CREfromDB(self) -> None:
        c = defs.CRE(
            id="243-243",
            doctype=defs.Credoctypes.CRE,
            description="CREdesc",
            name="CREname",
        )
        self.assertEqual(
            c,
            db.CREfromDB(
                db.CRE(external_id="243-243", description="CREdesc", name="CREname")
            ),
        )

    def test_add_cre(self) -> None:
        original_desc = str(uuid.uuid4())
        name = str(uuid.uuid4())

        c = defs.CRE(
            id="243-243",
            doctype=defs.Credoctypes.CRE,
            description=original_desc,
            name=name,
        )
        self.assertIsNone(
            self.collection.session.query(db.CRE).filter(db.CRE.name == c.name).first()
        )

        # happy path, add new cre
        newCRE = self.collection.add_cre(c)
        dbcre = (
            self.collection.session.query(db.CRE).filter(db.CRE.name == c.name).first()
        )  # ensure transaction happened (commit() called)
        self.assertIsNotNone(dbcre.id)
        self.assertEqual(dbcre.name, c.name)
        self.assertEqual(dbcre.description, c.description)
        self.assertEqual(dbcre.external_id, c.id)

        # ensure the right thing got returned
        self.assertEqual(newCRE.name, c.name)

        # ensure no accidental update (add only adds)
        c.description = "description2"
        newCRE = self.collection.add_cre(c)
        dbcre = (
            self.collection.session.query(db.CRE).filter(db.CRE.name == c.name).first()
        )
        # ensure original description
        self.assertEqual(dbcre.description, original_desc)
        # ensure original description
        self.assertEqual(newCRE.description, original_desc)

    def test_add_node(self) -> None:
        original_section = str(uuid.uuid4())
        name = str(uuid.uuid4())

        s = defs.Standard(
            doctype=defs.Credoctypes.Standard,
            section=original_section,
            subsection=original_section,
            name=name,
            tags=["788-788", "b", "c"],
        )

        self.assertIsNone(
            self.collection.session.query(db.Node)
            .filter(db.Node.name == s.name)
            .first()
        )

        # happy path, add new standard
        newStandard = self.collection.add_node(s)
        self.assertIsNotNone(newStandard)

        dbstandard = (
            self.collection.session.query(db.Node)
            .filter(db.Node.name == s.name)
            .first()
        )  # ensure transaction happened (commit() called)
        self.assertIsNotNone(dbstandard.id)
        self.assertEqual(dbstandard.name, s.name)
        self.assertEqual(dbstandard.section, s.section)
        self.assertEqual(dbstandard.subsection, s.subsection)
        self.assertEqual(
            newStandard.name, s.name
        )  # ensure the right thing got returned
        self.assertEqual(dbstandard.ntype, s.doctype.value)
        self.assertEqual(dbstandard.tags, ",".join(s.tags))
        # standards match on all of name,section, subsection <-- if you change even one of them it's a new entry

    def find_cres_of_cre(self) -> None:
        dbcre = db.CRE(description="CREdesc1", name="CREname1")
        groupless_cre = db.CRE(description="CREdesc2", name="CREname2")
        dbgroup = db.CRE(description="Groupdesc1", name="GroupName1")
        dbgroup2 = db.CRE(description="Groupdesc2", name="GroupName2")

        only_one_group = db.CRE(description="CREdesc3", name="CREname3")

        self.collection.session.add(dbcre)
        self.collection.session.add(groupless_cre)
        self.collection.session.add(dbgroup)
        self.collection.session.add(dbgroup2)
        self.collection.session.add(only_one_group)
        self.collection.session.commit()

        internalLink = db.InternalLinks(cre=dbcre.id, group=dbgroup.id, type="Contains")
        internalLink2 = db.InternalLinks(
            cre=dbcre.id, group=dbgroup2.id, type="Contains"
        )
        internalLink3 = db.InternalLinks(
            cre=only_one_group.id, group=dbgroup.id, type="Contains"
        )
        self.collection.session.add(internalLink)
        self.collection.session.add(internalLink2)
        self.collection.session.add(internalLink3)
        self.collection.session.commit()

        # happy path, find cre with 2 groups

        groups = self.collection.find_cres_of_cre(dbcre)
        if not groups:
            self.fail("Expected exactly 2 cres")
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups, [dbgroup, dbgroup2])

        # find cre with 1 group
        group = self.collection.find_cres_of_cre(only_one_group)

        if not group:
            self.fail("Expected exactly 1 cre")
        self.assertEqual(len(group), 1)
        self.assertEqual(group, [dbgroup])

        # ensure that None is return if there are no groups
        groups = self.collection.find_cres_of_cre(groupless_cre)
        self.assertIsNone(groups)

    def test_find_cres_of_standard(self) -> None:
        dbcre = db.CRE(description="CREdesc1", name="CREname1")
        dbgroup = db.CRE(description="CREdesc2", name="CREname2")
        dbstandard1 = db.Node(
            section="section1",
            name="standard1",
            ntype=defs.Standard.__name__,
        )
        group_standard = db.Node(
            section="section2",
            name="standard2",
            ntype=defs.Standard.__name__,
        )
        lone_standard = db.Node(
            section="section3",
            name="standard3",
            ntype=defs.Standard.__name__,
        )

        self.collection.session.add(dbcre)
        self.collection.session.add(dbgroup)
        self.collection.session.add(dbstandard1)
        self.collection.session.add(group_standard)
        self.collection.session.add(lone_standard)
        self.collection.session.commit()

        self.collection.session.add(db.Links(cre=dbcre.id, node=dbstandard1.id))
        self.collection.session.add(db.Links(cre=dbgroup.id, node=dbstandard1.id))
        self.collection.session.add(db.Links(cre=dbgroup.id, node=group_standard.id))
        self.collection.session.commit()

        # happy path, 1 group and 1 cre link to 1 standard
        cres = self.collection.find_cres_of_node(dbstandard1)

        if not cres:
            self.fail("Expected 2 cres")
        self.assertEqual(len(cres), 2)
        self.assertEqual(cres, [dbcre, dbgroup])

        # group links to standard
        cres = self.collection.find_cres_of_node(group_standard)

        if not cres:
            self.fail("Expected 1 cre")
        self.assertEqual(len(cres), 1)
        self.assertEqual(cres, [dbgroup])

        # no links = None
        cres = self.collection.find_cres_of_node(lone_standard)
        self.assertIsNone(cres)

    def test_get_CREs(self) -> None:
        """Given: a cre 'C1' that links to cres both as a group and a cre and other standards
        return the CRE in Document format"""
        collection = db.Node_collection()
        dbc1 = db.CRE(external_id="123-123", description="gcCD1", name="gcC1")
        dbc2 = db.CRE(description="gcCD2", name="gcC2", external_id="444-444")
        dbc3 = db.CRE(description="gcCD3", name="gcC3", external_id="555-555")
        db_id_only = db.CRE(
            description="c_get_by_internal_id_only",
            name="cgbiio",
            external_id="666-666",
        )
        dbs1 = db.Node(
            ntype=defs.Standard.__name__,
            name="gcS2",
            section="gc1",
            subsection="gc2",
            link="gc3",
            version="gc1.1.1",
        )

        dbs2 = db.Node(
            ntype=defs.Standard.__name__,
            name="gcS3",
            section="gc1",
            subsection="gc2",
            link="gc3",
            version="gc3.1.2",
        )

        parent_cre = db.CRE(
            external_id="999-999", description="parent cre", name="pcre"
        )
        parent_cre2 = db.CRE(
            external_id="888-888", description="parent cre2", name="pcre2"
        )
        partOf_cre = db.CRE(
            external_id="777-777", description="part of cre", name="poc"
        )

        collection.session.add(dbc1)
        collection.session.add(dbc2)
        collection.session.add(dbc3)
        collection.session.add(dbs1)
        collection.session.add(dbs2)
        collection.session.add(db_id_only)

        collection.session.add(parent_cre)
        collection.session.add(parent_cre2)
        collection.session.add(partOf_cre)
        collection.session.commit()

        collection.session.add(
            db.InternalLinks(type="Contains", group=dbc1.id, cre=dbc2.id)
        )
        collection.session.add(
            db.InternalLinks(type="Contains", group=dbc1.id, cre=dbc3.id)
        )
        collection.session.add(db.Links(type="Linked To", cre=dbc1.id, node=dbs1.id))

        collection.session.add(
            db.InternalLinks(
                type=defs.LinkTypes.Contains.value,
                group=parent_cre.id,
                cre=partOf_cre.id,
            )
        )
        collection.session.add(
            db.InternalLinks(
                type=defs.LinkTypes.Contains.value,
                group=parent_cre2.id,
                cre=partOf_cre.id,
            )
        )
        collection.session.commit()
        self.maxDiff = None

        # we can retrieve children cres
        self.assertEqual(
            [
                db.CREfromDB(parent_cre).add_link(
                    defs.Link(
                        document=db.CREfromDB(partOf_cre), ltype=defs.LinkTypes.Contains
                    )
                )
            ],
            collection.get_CREs(external_id=parent_cre.external_id),
        )
        self.assertEqual(
            [
                db.CREfromDB(parent_cre2).add_link(
                    defs.Link(
                        document=db.CREfromDB(partOf_cre), ltype=defs.LinkTypes.Contains
                    )
                )
            ],
            collection.get_CREs(external_id=parent_cre2.external_id),
        )

        # we can retrieve children cres with inverted multiple (PartOf) links to their parents
        self.assertEqual(
            [
                db.CREfromDB(partOf_cre)
                .add_link(
                    defs.Link(
                        document=db.CREfromDB(parent_cre), ltype=defs.LinkTypes.PartOf
                    )
                )
                .add_link(
                    defs.Link(
                        document=db.CREfromDB(parent_cre2), ltype=defs.LinkTypes.PartOf
                    )
                )
            ],
            collection.get_CREs(external_id=partOf_cre.external_id),
        )

        cd1 = defs.CRE(id="123-123", description="gcCD1", name="gcC1")
        cd2 = defs.CRE(id="444-444", description="gcCD2", name="gcC2")
        cd3 = defs.CRE(id="555-555", description="gcCD3", name="gcC3")
        c_id_only = defs.CRE(
            id="666-666", description="c_get_by_internal_id_only", name="cgbiio"
        )

        expected = [
            copy(cd1)
            .add_link(
                defs.Link(
                    ltype=defs.LinkTypes.LinkedTo,
                    document=defs.Standard(
                        name="gcS2",
                        section="gc1",
                        subsection="gc2",
                        hyperlink="gc3",
                        version="gc1.1.1",
                    ),
                )
            )
            .add_link(
                defs.Link(
                    ltype=defs.LinkTypes.Contains,
                    document=copy(cd2),
                )
            )
            .add_link(defs.Link(ltype=defs.LinkTypes.Contains, document=copy(cd3)))
        ]
        self.maxDiff = None
        shallow_cd1 = copy(cd1)
        shallow_cd1.links = []
        cd2.add_link(defs.Link(ltype=defs.LinkTypes.PartOf, document=shallow_cd1))
        cd3.add_link(defs.Link(ltype=defs.LinkTypes.PartOf, document=shallow_cd1))

        # empty returns empty
        self.assertEqual([], collection.get_CREs())

        # getting "group cre 1" by name returns gcC1
        res = collection.get_CREs(name="gcC1")
        self.assertEqual(len(expected), len(res))
        self.assertCountEqual(expected[0].todict(), res[0].todict())

        # getting "group cre 1" by id returns gcC1
        res = collection.get_CREs(external_id="123-123")
        self.assertEqual(len(expected), len(res))
        self.assertCountEqual(expected[0].todict(), res[0].todict())

        # getting "group cre 1" by partial id returns gcC1
        res = collection.get_CREs(external_id="12%", partial=True)
        self.assertEqual(len(expected), len(res))
        self.assertCountEqual(expected[0].todict(), res[0].todict())

        # getting "group cre 1" by partial name returns gcC1, gcC2 and gcC3
        res = collection.get_CREs(name="gcC%", partial=True)
        self.assertEqual(3, len(res))
        self.assertCountEqual(
            [expected[0].todict(), cd2.todict(), cd3.todict()],
            [r.todict() for r in res],
        )

        # getting "group cre 1" by partial name and partial id returns gcC1
        res = collection.get_CREs(external_id="1%", name="gcC%", partial=True)
        self.assertEqual(len(expected), len(res))
        self.assertCountEqual(expected[0].todict(), res[0].todict())

        # getting "group cre 1" by description returns gcC1
        res = collection.get_CREs(description="gcCD1")
        self.assertEqual(len(expected), len(res))
        self.assertCountEqual(expected[0].todict(), res[0].todict())

        # getting "group cre 1" by partial id and partial description returns gcC1
        res = collection.get_CREs(external_id="1%", description="gcC%", partial=True)
        self.assertEqual(len(expected), len(res))
        self.assertCountEqual(expected[0].todict(), res[0].todict())

        # getting all the gcC* cres by partial name and partial description returns gcC1, gcC2, gcC3
        res = collection.get_CREs(description="gcC%", name="gcC%", partial=True)
        want = [expected[0], cd2, cd3]
        for el in res:
            found = False
            for wel in want:
                if el.todict() == wel.todict():
                    found = True
            self.assertTrue(found)

        self.assertEqual([], collection.get_CREs(external_id="123-123", name="gcC5"))
        self.assertEqual([], collection.get_CREs(external_id="1234"))
        self.assertEqual([], collection.get_CREs(name="gcC5"))

        # add a standard to gcC1
        collection.session.add(db.Links(type="Linked To", cre=dbc1.id, node=dbs2.id))

        only_gcS2 = deepcopy(expected)  # save a copy of the current expected
        expected[0].add_link(
            defs.Link(
                ltype=defs.LinkTypes.LinkedTo,
                document=defs.Standard(
                    name="gcS3",
                    section="gc1",
                    subsection="gc2",
                    hyperlink="gc3",
                    version="gc3.1.2",
                ),
            )
        )
        # we can retrieve the cre with the standard
        res = collection.get_CREs(name="gcC1")
        self.assertCountEqual(expected[0].todict(), res[0].todict())

        #  we can retrieve ONLY the standard
        res = collection.get_CREs(name="gcC1", include_only=["gcS2"])
        self.assertDictEqual(only_gcS2[0].todict(), res[0].todict())

        ccd2 = copy(cd2)
        ccd2.links = []
        ccd3 = copy(cd3)
        ccd3.links = []
        no_standards = [
            copy(cd1)
            .add_link(
                defs.Link(
                    ltype=defs.LinkTypes.Contains,
                    document=ccd2,
                )
            )
            .add_link(defs.Link(ltype=defs.LinkTypes.Contains, document=ccd3))
        ]

        # if the standard is not linked, we retrieve as normal
        res = collection.get_CREs(name="gcC1", include_only=["gcS0"])
        self.assertEqual(no_standards, res)

        self.assertEqual([c_id_only], collection.get_CREs(internal_id=db_id_only.id))

    @patch.object(db.Node_collection, "get_CREs")
    def test_get_cre_by_db_id_returns_none_when_get_cres_empty(
        self, get_cres_mock
    ) -> None:
        get_cres_mock.return_value = []
        result = self.collection.get_cre_by_db_id(self.dbcre.id)
        self.assertIsNone(result)
        get_cres_mock.assert_called_once_with(external_id=self.dbcre.external_id)

    def test_get_all_nodes_and_cres_does_not_use_per_id_lookups(self) -> None:
        with patch.object(self.collection, "get_cre_by_db_id") as per_cre:
            with patch.object(self.collection, "get_nodes") as per_node:
                docs = self.collection._Node_collection__get_all_nodes_and_cres()
        per_cre.assert_not_called()
        per_node.assert_not_called()
        self.assertGreaterEqual(len(docs), 4)  # 2 CREs + BarStand + Unlinked

    def test_get_all_nodes_and_cres_cres_only_skips_nodes(self) -> None:
        docs = self.collection._Node_collection__get_all_nodes_and_cres(cres_only=True)
        self.assertTrue(all(d.doctype == defs.Credoctypes.CRE for d in docs))
        self.assertCountEqual(["CREname", "GroupName"], [d.name for d in docs])
        cre = next(d for d in docs if d.name == "CREname")
        self.assertTrue(
            any(
                link.document.name == "BarStand"
                for link in cre.links
                if link.document.doctype != defs.Credoctypes.CRE
            )
        )

    def test_get_all_nodes_and_cres_hydrates_same_as_per_id(self) -> None:
        batch = self.collection._Node_collection__get_all_nodes_and_cres()
        batch_cres = {d.id: d for d in batch if d.doctype == defs.Credoctypes.CRE}
        for db_id in [row[0] for row in self.collection.session.query(db.CRE.id).all()]:
            per_id = self.collection.get_cre_by_db_id(db_id)
            self.assertIsNotNone(per_id)
            self.assertEqual(per_id.todict(), batch_cres[per_id.id].todict())
        batch_nodes = [d for d in batch if d.doctype != defs.Credoctypes.CRE]
        self.assertTrue(any(n.name == "BarStand" for n in batch_nodes))
        self.assertTrue(any(n.name == "Unlinked" for n in batch_nodes))
        bar = next(n for n in batch_nodes if n.name == "BarStand")
        self.assertTrue(any(link.document.name == "CREname" for link in bar.links))

    def test_get_standards(self) -> None:
        """Given: a Standard 'S1' that links to cres
        return the Standard in Document format"""
        collection = db.Node_collection()
        docs: Dict[str, Union[db.CRE, db.Node]] = {
            "dbc1": db.CRE(external_id="123-123", description="CD1", name="C1"),
            "dbc2": db.CRE(external_id="222-222", description="CD2", name="C2"),
            "dbc3": db.CRE(external_id="333-333", description="CD3", name="C3"),
            "dbs1": db.Node(
                ntype=defs.Standard.__name__,
                name="S1",
                section="111-111",
                section_id="123-123",
                subsection="222-222",
                link="333-333",
                version="4",
            ),
        }
        links = [("dbc1", "dbs1"), ("dbc2", "dbs1"), ("dbc3", "dbs1")]
        for k, v in docs.items():
            collection.session.add(v)
        collection.session.commit()

        for cre, standard in links:
            collection.session.add(
                db.Links(type="Linked To", cre=docs[cre].id, node=docs[standard].id)
            )
        collection.session.commit()

        expected = [
            defs.Standard(
                name="S1",
                section="111-111",
                sectionID="123-123",
                subsection="222-222",
                hyperlink="333-333",
                version="4",
                links=[
                    defs.Link(
                        ltype=defs.LinkTypes.LinkedTo,
                        document=defs.CRE(id="123-123", name="C1", description="CD1"),
                    ),
                    defs.Link(
                        ltype=defs.LinkTypes.LinkedTo,
                        document=defs.CRE(id="222-222", name="C2", description="CD2"),
                    ),
                    defs.Link(
                        ltype=defs.LinkTypes.LinkedTo,
                        document=defs.CRE(id="333-333", name="C3", description="CD3"),
                    ),
                ],
            )
        ]

        res = collection.get_nodes(name="S1")
        self.assertEqual(expected, res)

    def test_get_nodes_with_pagination(self) -> None:
        """Given: a Standard 'S1' that links to cres
        return the Standard in Document format and the total pages and the page we are in
        """
        collection = db.Node_collection()
        docs: Dict[str, Union[db.Node, db.CRE]] = {
            "dbc1": db.CRE(external_id="123-123", description="CD1", name="C1"),
            "dbc2": db.CRE(external_id="222-222", description="CD2", name="C2"),
            "dbc3": db.CRE(external_id="333-333", description="CD3", name="C3"),
            "dbs1": db.Node(
                name="S1",
                section="111-111",
                section_id="123-123",
                subsection="222-222",
                link="333-333",
                version="4",
                ntype=defs.Standard.__name__,
            ),
        }
        links = [("dbc1", "dbs1"), ("dbc2", "dbs1"), ("dbc3", "dbs1")]
        for k, v in docs.items():
            collection.session.add(v)
        collection.session.commit()

        for cre, standard in links:
            collection.session.add(
                db.Links(
                    cre=docs[cre].id,
                    node=docs[standard].id,
                    type=defs.LinkTypes.LinkedTo,
                )
            )
        collection.session.commit()

        expected = [
            defs.Standard(
                name="S1",
                section="111-111",
                sectionID="123-123",
                subsection="222-222",
                hyperlink="333-333",
                version="4",
                links=[
                    defs.Link(
                        document=defs.CRE(name="C1", description="CD1", id="123-123"),
                        ltype=defs.LinkTypes.LinkedTo,
                    ),
                    defs.Link(
                        document=defs.CRE(id="222-222", name="C2", description="CD2"),
                        ltype=defs.LinkTypes.LinkedTo,
                    ),
                    defs.Link(
                        document=defs.CRE(id="333-333", name="C3", description="CD3"),
                        ltype=defs.LinkTypes.LinkedTo,
                    ),
                ],
            )
        ]
        total_pages, res, _ = collection.get_nodes_with_pagination(name="S1")
        self.assertEqual(total_pages, 1)
        self.assertEqual(expected, res)

        only_c1 = [
            defs.Standard(
                name="S1",
                section="111-111",
                sectionID="123-123",
                subsection="222-222",
                hyperlink="333-333",
                version="4",
                links=[
                    defs.Link(
                        document=defs.CRE(name="C1", description="CD1", id="123-123"),
                        ltype=defs.LinkTypes.LinkedTo,
                    )
                ],
            )
        ]
        _, res, _ = collection.get_nodes_with_pagination(name="S1", include_only=["C1"])
        self.assertEqual(only_c1, res)
        _, res, _ = collection.get_nodes_with_pagination(
            name="S1", include_only=["123-123"]
        )
        self.assertEqual(only_c1, res)

        self.assertEqual(
            collection.get_nodes_with_pagination(name="this should not exit"),
            (None, None, None),
        )

    def test_add_internal_link(self) -> None:
        """test that internal links are added successfully,
        edge cases:
            cre or group don't exist
            called on a cycle scenario"""

        cres = {
            "dbca": self.collection.add_cre(
                defs.CRE(id="111-111", description="CA", name="CA")
            ),
            "dbcb": self.collection.add_cre(
                defs.CRE(id="222-222", description="CB", name="CB")
            ),
            "dbcc": self.collection.add_cre(
                defs.CRE(id="333-333", description="CC", name="CC")
            ),
        }

        # happy path
        self.collection.add_internal_link(
            higher=cres["dbca"], lower=cres["dbcb"], ltype=defs.LinkTypes.Related
        )

        #   "happy path, internal link exists"
        res = (
            self.collection.session.query(db.InternalLinks)
            .filter(
                db.InternalLinks.group == cres["dbca"].id,
                db.InternalLinks.cre == cres["dbcb"].id,
            )
            .first()
        )
        self.assertEqual((res.group, res.cre), (cres["dbca"].id, cres["dbcb"].id))

        # no cycle, free to insert
        self.collection.add_internal_link(
            higher=cres["dbcb"], lower=cres["dbcc"], ltype=defs.LinkTypes.Related
        )
        res = (
            self.collection.session.query(db.InternalLinks)
            .filter(
                db.InternalLinks.group == cres["dbcb"].id,
                db.InternalLinks.cre == cres["dbcc"].id,
            )
            .first()
        )
        self.assertEqual((res.group, res.cre), (cres["dbcb"].id, cres["dbcc"].id))

        # introdcues a cycle, should not be inserted
        self.collection.add_internal_link(
            higher=cres["dbcc"], lower=cres["dbca"], ltype=defs.LinkTypes.Related
        )

        # cycles are not inserted branch
        none_res = (
            self.collection.session.query(db.InternalLinks)
            .filter(
                db.InternalLinks.group == cres["dbcc"].id,
                db.InternalLinks.cre == cres["dbca"].id,
            )
            .one_or_none()
        )
        self.assertIsNone(none_res)

    def test_text_search(self) -> None:
        """Given:
         a cre(id="111-111"23-456,name=foo,description='lorem ipsum foo+bar')
         a standard(name=Bar,section=blah,subsection=foo, hyperlink='https://example.com/blah/foo')
         a standard(name=Bar,section=blah,subsection=foo1, hyperlink='https://example.com/blah/foo1')
         a standard(name=Bar,section=blah1,subsection=foo, hyperlink='https://example.com/blah1/foo')

        full_text_search('123-456') returns cre:foo
        full_text_search('CRE:foo') and full_text_search('CRE foo') returns cre:foo
        full_text_search('CRE:123-456') and full_text_search('CRE 123-456') returns cre:foo

        full_text_search('Standard:Bar') and full_text_search('Standard Bar') returns: [standard:Bar:blah:foo,
                                                   standard:Bar:blah:foo1,
                                                   standard:Bar:blah1:foo]

        full_text_search('Standard:blah') and full_text_search('Standard blah')  returns [standard:Bar::blah:foo,
                                                                                          standard:Bar:blah:foo1]
        full_text_search('Standard:blah:foo') returns [standard:Bar:blah:foo]
        full_text_search('Standard:foo') returns [standard:Bar:blah:foo,
                                                  standard:Bar:blah1:foo]
        <Same for searching with hyperlink>

        full_text_search('ipsum') returns cre:foo
        full_text_search('foo') returns [cre:foo,standard:Bar:blah:foo, standard:Bar:blah:foo1,standard:Bar:blah1:foo]
        """
        collection = db.Node_collection()
        cre = defs.CRE(
            id="123-456", name="textSearchCRE", description="lorem ipsum tsSection+tsC"
        )
        collection.add_cre(cre)

        s1 = defs.Standard(
            name="textSearchStandard",
            section="tsSection",
            subsection="tsSubSection",
            hyperlink="https://example.com/tsSection/tsSubSection",
        )
        collection.add_node(s1)
        s2 = defs.Standard(
            name="textSearchStandard",
            section="tsSection",
            subsection="tsSubSection1",
            hyperlink="https://example.com/tsSection/tsSubSection1",
        )
        collection.add_node(s2)
        s3 = defs.Standard(
            name="textSearchStandard",
            section="tsSection1",
            subsection="tsSubSection1",
            hyperlink="https://example.com/tsSection1/tsSubSection1",
        )
        collection.add_node(s3)
        t1 = defs.Tool(
            name="textSearchTool",
            tooltype=defs.ToolTypes.Offensive,
            hyperlink="https://example.com/textSearchTool",
            description="test text search with tool",
            sectionID="15",
            section="rule 15",
        )
        collection.add_node(t1)
        collection.session.commit()
        expected: Dict[str, List[Any]] = {
            "123-456": [cre],
            "CRE:textSearchCRE": [cre],
            "CRE textSearchCRE": [cre],
            "CRE:123-456": [cre],
            "CRE 123-456": [cre],
            "Standard:textSearchStandard": [s1, s2, s3],
            "Standard textSearchStandard": [s1, s2, s3],
            "Standard:tsSection": [s1, s2],
            "Standard tsSection": [s1, s2],
            "Standard:tsSection:tsSubSection1": [s2],
            "Standard tsSection tsSubSection1": [s2],
            "Standard:tsSubSection1": [s2, s3],
            "Standard tsSubSection1": [s2, s3],
            "Standard:https://example.com/tsSection/tsSubSection1": [s2],
            "Standard https://example.com/tsSection1/tsSubSection1": [s3],
            "https://example.com/tsSection": [s1, s2, s3],
            "ipsum": [cre],
            "tsSection": [cre, s1, s2, s3],
            "https://example.com/textSearchTool": [t1],
            "text search": [t1],
        }
        self.maxDiff = None
        for k, val in expected.items():
            res = self.collection.text_search(k)
            self.assertCountEqual(res, val)

    def test_text_search_expands_xxe_aliases(self) -> None:
        xxe_cre = defs.CRE(
            id="764-507",
            name="Restrict XML parsing (against XXE)",
        )
        cwe_611 = defs.Standard(
            name="CWE",
            section="Improper Restriction of XML External Entity Reference",
            sectionID="611",
            hyperlink="https://cwe.mitre.org/data/definitions/611.html",
        )

        self.collection.add_cre(xxe_cre)
        self.collection.add_node(cwe_611)

        results = self.collection.text_search("XXE")

        self.assertIn("764-507", [doc.id for doc in results if doc.doctype == "CRE"])
        self.assertTrue(
            any(
                doc.doctype == "Standard"
                and doc.name == "CWE"
                and doc.sectionID == "611"
                for doc in results
            )
        )

    def test_text_search_escapes_wildcards_skips_single_char_and_limits_fuzzy(
        self,
    ) -> None:
        cre = defs.CRE(id="900-001", name="Rate limiting", description="protect login")
        self.collection.add_cre(cre)
        pct_node = defs.Standard(
            name="TestStd",
            section="100% pass_rate check",
            subsection="sub1",
            hyperlink="https://example.com/100",
        )
        plain_node = defs.Standard(
            name="OtherStd",
            section="completely unrelated text",
            subsection="sub2",
            hyperlink="https://example.com/other",
        )
        pct_lookalike = defs.Standard(
            name="OtherStd",
            section="100 percent coverage",
            subsection="sub3",
            hyperlink="https://example.com/other-pct",
        )
        underscore_lookalike = defs.Standard(
            name="OtherStd",
            section="pass rate check",
            subsection="sub4",
            hyperlink="https://example.com/other-under",
        )
        backslash_node = defs.Standard(
            name="OtherStd",
            section=r"escape\slash check",
            subsection="sub5",
            hyperlink="https://example.com/other-slash",
        )
        self.collection.add_node(pct_node)
        self.collection.add_node(plain_node)
        self.collection.add_node(pct_lookalike)
        self.collection.add_node(underscore_lookalike)
        self.collection.add_node(backslash_node)

        # Single-character fuzzy queries must not scan the whole DB
        self.assertEqual([], self.collection.text_search("e"))
        self.assertEqual([], self.collection.text_search("%"))
        self.assertEqual([], self.collection.text_search("_"))

        # Multi-char queries containing LIKE wildcards or backslashes must match literally
        pct_results = self.collection.text_search("100%")
        self.assertEqual(["100% pass_rate check"], [r.section for r in pct_results])

        underscore_results = self.collection.text_search("pass_rate")
        self.assertEqual(
            ["100% pass_rate check"], [r.section for r in underscore_results]
        )

        backslash_results = self.collection.text_search(r"escape\slash")
        self.assertEqual(
            [r"escape\slash check"], [r.section for r in backslash_results]
        )

        # Tuple identity keys preserve field boundaries and handle Code nodes safely
        colon_a = defs.Standard(
            name="KeyStd",
            section="a:b",
            sectionID="c",
            subsection="sub",
            hyperlink="https://example.com/colon-a",
        )
        colon_b = defs.Standard(
            name="KeyStd",
            section="a",
            sectionID="b:c",
            subsection="sub",
            hyperlink="https://example.com/colon-b",
        )
        code_node = defs.Code(
            name="SampleRepoXYZ",
            hyperlink="https://example.com/sample-repo",
        )
        self.collection.add_node(colon_a)
        self.collection.add_node(colon_b)
        self.collection.add_node(code_node)
        self.collection.session.commit()

        self.assertEqual(2, len(self.collection.text_search("KeyStd")))
        code_results = self.collection.text_search("SampleRepoXYZ")
        self.assertEqual(["SampleRepoXYZ"], [r.name for r in code_results])

        # Overlapping alias terms must exclude already-selected IDs before LIMIT
        for idx in range(60):
            self.collection.add_cre(
                defs.CRE(
                    id=f"930-{idx:03d}",
                    name=f"XXE and XML External Entity {idx:03d}",
                )
            )
        for idx in range(60, 100):
            self.collection.add_cre(
                defs.CRE(
                    id=f"930-{idx:03d}",
                    name=f"XML External Entity only {idx:03d}",
                )
            )
        self.collection.session.commit()

        xxe_results = self.collection.text_search("xxe")
        xxe_cres = [doc for doc in xxe_results if isinstance(doc, defs.CRE)]
        self.assertEqual(db.MAX_FUZZY_SEARCH_RESULTS, len(xxe_cres))

        # Fuzzy results are capped per type (CREs and nodes) and ordered deterministically
        for idx in range(db.MAX_FUZZY_SEARCH_RESULTS + 15):
            self.collection.add_cre(
                defs.CRE(id=f"910-{idx:03d}", name=f"bulktarget item {idx}")
            )
        self.collection.session.commit()

        capped = self.collection.text_search("bulktarget")
        self.assertEqual(db.MAX_FUZZY_SEARCH_RESULTS, len(capped))
        self.assertEqual("910-000", capped[0].id)

        # Matching nodes filling the node cap must not hide matching CREs
        auth_cre = defs.CRE(id="920-001", name="Authentication controls")
        self.collection.add_cre(auth_cre)
        for idx in range(db.MAX_FUZZY_SEARCH_RESULTS + 20):
            self.collection.add_node(
                defs.Standard(
                    name="AuthStd",
                    section=f"Authentication requirement {idx:03d}",
                    sectionID=f"A-{idx:03d}",
                    hyperlink=f"https://example.com/auth/{idx}",
                )
            )
        self.collection.session.commit()

        mixed = self.collection.text_search("authentic")
        mixed_cres = [doc for doc in mixed if isinstance(doc, defs.CRE)]
        mixed_nodes = [doc for doc in mixed if not isinstance(doc, defs.CRE)]
        self.assertEqual(["920-001"], [cre.id for cre in mixed_cres])
        self.assertEqual(db.MAX_FUZZY_SEARCH_RESULTS, len(mixed_nodes))
        self.assertEqual("Authentication controls", mixed[0].name)

        # Distinct CRE rows sharing an external_id must not collapse in fuzzy results
        self.collection.add_cre(defs.CRE(id="940-001", name="SharedExt Alpha"))
        self.collection.add_cre(defs.CRE(id="940-001", name="SharedExt Beta"))
        self.collection.session.commit()

        shared_ext_results = self.collection.text_search("SharedExt")
        self.assertEqual(
            ["SharedExt Alpha", "SharedExt Beta"],
            [doc.name for doc in shared_ext_results],
        )

    def test_dbNodeFromNode(self) -> None:
        data = {
            "tool": defs.Tool(
                name="fooTool",
                description="lorem ipsum tsSection+tsC",
                tooltype=defs.ToolTypes.Defensive,
                tags=["111-111", "222-222", "333-333"],
            ),
            "standard": defs.Standard(
                name="stand", section="s1", subsection="s2", version="s3"
            ),
            "code": defs.Code(
                name="ccc",
                description="c2",
                hyperlink="https://example.com/code/hyperlink",
                tags=["111-111", "222-222"],
            ),
        }
        expected = {
            "tool": db.Node(
                name="fooTool",
                description="lorem ipsum tsSection+tsC",
                tags=",".join(
                    [defs.ToolTypes.Defensive.value, "111-111", "222-222", "333-333"]
                ),
                ntype=defs.Credoctypes.Tool.value,
            ),
            "standard": db.Node(
                name="stand",
                section="s1",
                subsection="s2",
                version="s3",
                ntype=defs.Credoctypes.Standard.value,
            ),
            "code": db.Node(
                name="ccc",
                description="c2",
                link="https://example.com/code/hyperlink",
                tags="111-111,222-222",
                ntype=defs.Credoctypes.Code.value,
            ),
        }
        for k, v in data.items():
            nd = db.dbNodeFromNode(v)
            for vname, var in vars(nd).items():
                if var and not vname.startswith("_"):
                    self.assertEqual(var, vars(expected[k]).get(vname))

    def test_nodeFromDB(self) -> None:
        expected = {
            "tool": defs.Tool(
                name="fooTool",
                description="lorem ipsum tsSection+tsC",
                tooltype=defs.ToolTypes.Defensive,
                tags=["111-111", "222-222", "333-333"],
            ),
            "standard": defs.Standard(
                name="stand", section="s1", subsection="s2", version="s3"
            ),
            "code": defs.Code(
                name="ccc",
                description="c2",
                hyperlink="https://example.com/code/hyperlink",
                tags=["111-111", "222-222"],
            ),
        }
        data = {
            "tool": db.Node(
                name="fooTool",
                description="lorem ipsum tsSection+tsC",
                tags=",".join(
                    [defs.ToolTypes.Defensive.value, "111-111", "222-222", "333-333"]
                ),
                ntype=defs.Credoctypes.Tool.value,
            ),
            "standard": db.Node(
                name="stand",
                section="s1",
                subsection="s2",
                version="s3",
                ntype=defs.Credoctypes.Standard.value,
            ),
            "code": db.Node(
                name="ccc",
                description="c2",
                link="https://example.com/code/hyperlink",
                tags="111-111,222-222",
                ntype=defs.Credoctypes.Code.value,
            ),
        }
        for k, v in data.items():
            nd = db.nodeFromDB(v)
            for vname, var in vars(nd).items():
                if var and not vname.startswith("_"):
                    self.assertCountEqual(var, vars(expected[k]).get(vname))

    def test_object_select(self) -> None:
        dbnode1 = db.Node(
            name="fooTool",
            description="lorem ipsum tsSection+tsC",
            tags=f"{defs.ToolTypes.Defensive.value},1",
        )
        dbnode2 = db.Node(
            name="fooTool",
            description="lorem2",
            link="https://example.com/foo/bar",
            tags=f"{defs.ToolTypes.Defensive.value},1",
        )

        self.collection = db.Node_collection()
        collection = db.Node_collection()
        collection.session.add(dbnode1)
        collection.session.add(dbnode2)
        self.assertEqual(collection.object_select(dbnode1), [dbnode1])
        self.assertEqual(collection.object_select(dbnode2), [dbnode2])
        self.assertCountEqual(
            collection.object_select(db.Node(name="fooTool")), [dbnode1, dbnode2]
        )

        self.assertEqual(collection.object_select(None), [])

    def test_get_root_cres(self):
        """Given:
        6 CRES:
            * C0 <-- Root
            * C1 <-- Root
            * C2 Part Of C0
            * C3 Part Of C1
            * C4 Part Of C2
            * C5 Related to C0
            * C6 Part Of C1
            * C7 Contains C6 <-- Root
        3 Nodes:
            * N0  Unlinked
            * N1 Linked To C1
            * N2 Linked to C2
            * N3 Linked to C3
            * N4 Linked to C4
        Get_root_cres should return C0, C1
        """
        cres = []
        nodes = []
        dbcres = []
        dbnodes = []

        # clean the db from setup
        sqla.session.remove()
        sqla.drop_all()
        sqla.create_all()

        collection = db.Node_collection().with_graph()

        for i in range(0, 8):
            if i == 0 or i == 1:
                cres.append(defs.CRE(name=f">> C{i}", id=f"{i}{i}{i}-{i}{i}{i}"))
            else:
                cres.append(defs.CRE(name=f"C{i}", id=f"{i}{i}{i}-{i}{i}{i}"))

            dbcres.append(collection.add_cre(cres[i]))
            nodes.append(defs.Standard(section=f"S{i}", name=f"N{i}"))
            dbnodes.append(collection.add_node(nodes[i]))
            cres[i].add_link(
                defs.Link(document=copy(nodes[i]), ltype=defs.LinkTypes.LinkedTo)
            )
            collection.add_link(
                cre=dbcres[i], node=dbnodes[i], ltype=defs.LinkTypes.LinkedTo
            )

        cres[0].add_link(
            defs.Link(document=cres[2].shallow_copy(), ltype=defs.LinkTypes.Contains)
        )
        cres[1].add_link(
            defs.Link(document=cres[3].shallow_copy(), ltype=defs.LinkTypes.Contains)
        )
        cres[2].add_link(
            defs.Link(document=cres[4].shallow_copy(), ltype=defs.LinkTypes.Contains)
        )

        cres[3].add_link(
            defs.Link(document=cres[5].shallow_copy(), ltype=defs.LinkTypes.Contains)
        )
        cres[6].add_link(
            defs.Link(document=cres[7].shallow_copy(), ltype=defs.LinkTypes.PartOf)
        )
        collection.add_internal_link(
            higher=dbcres[0], lower=dbcres[2], ltype=defs.LinkTypes.Contains
        )
        collection.add_internal_link(
            higher=dbcres[1], lower=dbcres[3], ltype=defs.LinkTypes.Contains
        )
        collection.add_internal_link(
            higher=dbcres[2], lower=dbcres[4], ltype=defs.LinkTypes.Contains
        )
        collection.add_internal_link(
            higher=dbcres[3], lower=dbcres[5], ltype=defs.LinkTypes.Contains
        )
        collection.add_internal_link(
            higher=dbcres[7], lower=dbcres[6], ltype=defs.LinkTypes.Contains
        )
        cres[7].add_link(
            defs.Link(document=cres[6].shallow_copy(), ltype=defs.LinkTypes.Contains)
        )

        root_cres = collection.get_root_cres()
        self.maxDiff = None
        self.assertCountEqual(root_cres, [cres[0], cres[1], cres[7]])

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_disconnected(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = False
        gap_mock.return_value = (None, None)

        self.assertEqual(db.gap_analysis(collection.neo_db, ["788-788", "b"]), None)

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_no_nodes(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = True

        gap_mock.return_value = ([], [])
        self.assertEqual(
            db.gap_analysis(collection.neo_db, ["788-788", "b"]),
            (["788-788", "b"], {}, {}),
        )
        self.assertFalse(
            collection.gap_analysis_exists(make_resources_key(["788-788", "b"])),
            "empty grouped_paths must not be written as a SQL GA cache row",
        )

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_paths_without_base_standard_nodes(self, gap_mock):
        """Neo paths whose starts were missing from ``base_standard`` must still persist."""
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        gap_mock.return_value = (
            [],
            [
                {
                    "start": defs.CRE(name="bob", id="788-788"),
                    "end": defs.CRE(name="bob", id="788-789"),
                    "path": path,
                }
            ],
        )
        expected = (
            ["788-788", "788-789"],
            {
                "788-788": {
                    "start": defs.CRE(name="bob", id="788-788"),
                    "paths": {
                        "788-789": {
                            "end": defs.CRE(name="bob", id="788-789"),
                            "path": path,
                            "score": 0,
                        }
                    },
                    "extra": 0,
                }
            },
            {"788-788": {"paths": {}}},
        )
        self.maxDiff = None
        self.assertEqual(
            db.gap_analysis(collection.neo_db, ["788-788", "788-789"]), expected
        )
        self.assertTrue(
            collection.gap_analysis_exists(make_resources_key(["788-788", "788-789"])),
        )

    def test_add_gap_analysis_result_skips_empty_primary_insert(self):
        collection = db.Node_collection()
        key = make_resources_key(["788-788", "b"])
        collection.add_gap_analysis_result(key, '{"result": {}}')
        self.assertIsNone(
            collection.session.query(db.GapAnalysisResults)
            .filter(db.GapAnalysisResults.cache_key == key)
            .first()
        )
        self.assertFalse(collection.gap_analysis_exists(key))

    def test_add_gap_analysis_result_does_not_clobber_material_primary(self):
        collection = db.Node_collection()
        key = make_resources_key(["788-788", "b"])
        material = '{"result": {"111-111": {"paths": {}}}}'
        collection.add_gap_analysis_result(key, material)
        collection.add_gap_analysis_result(key, '{"result": {}}')
        row = (
            collection.session.query(db.GapAnalysisResults)
            .filter(db.GapAnalysisResults.cache_key == key)
            .first()
        )
        self.assertEqual(row.ga_object, material)
        self.assertTrue(collection.gap_analysis_exists(key))

    def test_add_gap_analysis_result_allows_material_over_empty_primary(self):
        collection = db.Node_collection()
        key = make_resources_key(["788-788", "b"])
        collection.session.add(
            db.GapAnalysisResults(cache_key=key, ga_object='{"result": {}}')
        )
        collection.session.commit()
        material = '{"result": {"111-111": {"paths": {}}}}'
        collection.add_gap_analysis_result(key, material)
        row = (
            collection.session.query(db.GapAnalysisResults)
            .filter(db.GapAnalysisResults.cache_key == key)
            .first()
        )
        self.assertEqual(row.ga_object, material)

    def test_add_gap_analysis_result_allows_empty_subresource(self):
        collection = db.Node_collection()
        sub = make_subresources_key(["788-788", "b"], "111-111")
        collection.add_gap_analysis_result(sub, '{"result": {}}')
        row = (
            collection.session.query(db.GapAnalysisResults)
            .filter(db.GapAnalysisResults.cache_key == sub)
            .first()
        )
        self.assertIsNotNone(row)
        self.assertEqual(row.ga_object, '{"result": {}}')

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_removes_stale_empty_primary_when_neo_empty(self, gap_mock):
        """Placeholder ``{"result":{}}`` rows must not survive a recompute with no Neo paths."""
        collection = db.Node_collection()
        collection.neo_db.connected = True
        key = make_resources_key(["788-788", "b"])
        collection.session.add(
            db.GapAnalysisResults(cache_key=key, ga_object='{"result": {}}')
        )
        sub = make_subresources_key(["788-788", "b"], "111-111")
        collection.session.add(
            db.GapAnalysisResults(cache_key=sub, ga_object='{"result": {}}')
        )
        collection.session.commit()
        self.assertFalse(collection.gap_analysis_exists(key))

        gap_mock.return_value = ([], [])
        db.gap_analysis(collection.neo_db, ["788-788", "b"])

        self.assertIsNone(
            collection.session.query(db.GapAnalysisResults)
            .filter(db.GapAnalysisResults.cache_key == key)
            .first(),
        )
        self.assertIsNone(
            collection.session.query(db.GapAnalysisResults)
            .filter(db.GapAnalysisResults.cache_key == sub)
            .first(),
        )

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_no_links(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = True

        gap_mock.return_value = ([defs.CRE(name="bob", id="111-111")], [])
        self.maxDiff = None
        self.assertEqual(
            db.gap_analysis(collection.neo_db, ["788-788", "b"]),
            (
                ["788-788", "b"],
                {
                    "111-111": {
                        "start": defs.CRE(name="bob", id="111-111"),
                        "paths": {},
                        "extra": 0,
                    }
                },
                {"111-111": {"paths": {}}},
            ),
        )

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_one_link(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        gap_mock.return_value = (
            [defs.CRE(name="bob", id="788-788")],
            [
                {
                    "start": defs.CRE(name="bob", id="788-788"),
                    "end": defs.CRE(name="bob", id="788-789"),
                    "path": path,
                }
            ],
        )
        expected = (
            ["788-788", "788-789"],
            {
                "788-788": {
                    "start": defs.CRE(name="bob", id="788-788"),
                    "paths": {
                        "788-789": {
                            "end": defs.CRE(name="bob", id="788-789"),
                            "path": path,
                            "score": 0,
                        }
                    },
                    "extra": 0,
                }
            },
            {"788-788": {"paths": {}}},
        )
        self.maxDiff = None
        self.assertEqual(
            db.gap_analysis(collection.neo_db, ["788-788", "788-789"]), expected
        )

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_one_weak_link(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="111-111"),
            },
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="222-222"),
            },
            {
                "end": defs.CRE(name="bob", id="333-333"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="222-222"),
            },
        ]
        gap_mock.return_value = (
            [defs.CRE(name="bob", id="111-111")],
            [
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path,
                }
            ],
        )
        expected = (
            ["788-788", "b"],
            {
                "111-111": {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "paths": {},
                    "extra": 1,
                }
            },
            {
                "111-111": {
                    "paths": {
                        "222-222": {
                            "end": defs.CRE(name="bob", id="222-222"),
                            "path": path,
                            "score": 4,
                        }
                    }
                }
            },
        )
        self.maxDiff = None
        self.assertEqual(db.gap_analysis(collection.neo_db, ["788-788", "b"]), expected)

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_duplicate_link_path_existing_lower(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        path2 = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        gap_mock.return_value = (
            [defs.CRE(name="bob", id="111-111")],
            [
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path,
                },
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path2,
                },
            ],
        )
        expected = (
            ["788-788", "b"],
            {
                "111-111": {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "paths": {
                        "222-222": {
                            "end": defs.CRE(name="bob", id="222-222"),
                            "path": path,
                            "score": 0,
                        }
                    },
                    "extra": 0,
                },
            },
            {"111-111": {"paths": {}}},
        )
        self.assertEqual(db.gap_analysis(collection.neo_db, ["788-788", "b"]), expected)

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_duplicate_link_path_existing_lower_new_in_extras(
        self, gap_mock
    ):
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        path2 = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        gap_mock.return_value = (
            [defs.CRE(name="bob", id="111-111")],
            [
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path,
                },
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path2,
                },
            ],
        )
        expected = (
            ["788-788", "b"],
            {
                "111-111": {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "paths": {
                        "222-222": {
                            "end": defs.CRE(name="bob", id="222-222"),
                            "path": path,
                            "score": 0,
                        }
                    },
                    "extra": 0,
                },
            },
            {"111-111": {"paths": {}}},
        )
        self.assertEqual(db.gap_analysis(collection.neo_db, ["788-788", "b"]), expected)

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_duplicate_link_path_existing_higher(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        path2 = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        gap_mock.return_value = (
            [defs.CRE(name="bob", id="111-111")],
            [
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path2,
                },
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path,
                },
            ],
        )
        expected = (
            ["788-788", "b"],
            {
                "111-111": {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "paths": {
                        "222-222": {
                            "end": defs.CRE(name="bob", id="222-222"),
                            "path": path,
                            "score": 0,
                        }
                    },
                    "extra": 0,
                }
            },
            {"111-111": {"paths": {}}},
        )
        self.assertEqual(db.gap_analysis(collection.neo_db, ["788-788", "b"]), expected)

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_duplicate_link_path_existing_higher_and_in_extras(
        self, gap_mock
    ):
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        path2 = [
            {
                "end": defs.CRE(name="bob", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="788-788"),
            },
            {
                "end": defs.CRE(name="bob", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob", id="788-788"),
            },
        ]
        gap_mock.return_value = (
            [defs.CRE(name="bob", id="111-111")],
            [
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path2,
                },
                {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "end": defs.CRE(name="bob", id="222-222"),
                    "path": path,
                },
            ],
        )
        expected = (
            ["788-788", "b"],
            {
                "111-111": {
                    "start": defs.CRE(name="bob", id="111-111"),
                    "paths": {
                        "222-222": {
                            "end": defs.CRE(name="bob", id="222-222"),
                            "path": path,
                            "score": 0,
                        }
                    },
                    "extra": 0,
                }
            },
            {"111-111": {"paths": {}}},
        )
        self.assertEqual(db.gap_analysis(collection.neo_db, ["788-788", "b"]), expected)

    @patch.object(db.NEO_DB, "gap_analysis")
    def test_gap_analysis_dump_to_cache(self, gap_mock):
        collection = db.Node_collection()
        collection.neo_db.connected = True
        path = [
            {
                "end": defs.CRE(name="bob1", id="111-111"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob7", id="788-788"),
                "score": 0,
            },
            {
                "end": defs.CRE(name="bob2", id="222-222"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob1", id="111-111"),
                "score": 2,
            },
            {
                "end": defs.CRE(name="bob1", id="111-111"),
                "relationship": "RELATED",
                "start": defs.CRE(name="bob2", id="222-222"),
                "score": 2,
            },
            {
                "end": defs.CRE(name="bob3", id="333-333"),
                "relationship": "LINKED_TO",
                "start": defs.CRE(name="bob2", id="222-222"),
                "score": 4,
            },
        ]
        gap_mock.return_value = (
            [defs.CRE(name="bob7", id="788-788")],
            [
                {
                    "start": defs.CRE(name="bob7", id="788-788"),
                    "end": defs.CRE(name="bob2", id="222-222"),
                    "path": path,
                }
            ],
        )

        expected_response = (
            ["788-788", "222-222"],
            {
                "788-788": {
                    "start": defs.CRE(name="bob7", id="788-788"),
                    "paths": {},
                    "extra": 1,
                }
            },
            {
                "788-788": {
                    "paths": {
                        "222-222": {
                            "end": defs.CRE(name="bob2", id="222-222"),
                            "path": path,
                            "score": 4,
                        }
                    }
                }
            },
        )
        response = db.gap_analysis(collection.neo_db, ["788-788", "222-222"])

        self.maxDiff = None
        self.assertEqual(
            response, (expected_response[0], expected_response[1], expected_response[2])
        )
        self.assertEqual(
            collection.gap_analysis_exists(make_resources_key(["788-788", "222-222"])),
            True,
        )
        self.assertEqual(
            collection.get_gap_analysis_result(
                make_resources_key(["788-788", "222-222"])
            ),
            flask_json.dumps({"result": expected_response[1]}),
        )
        self.assertEqual(
            collection.get_gap_analysis_result(
                make_subresources_key(["788-788", "222-222"], "788-788")
            ),
            flask_json.dumps({"result": expected_response[2]["788-788"]}),
        )

    def test_neo_db_parse_node_code(self):
        name = "name"
        description = "description"
        tags = "tags"
        version = "version"
        hyperlink = "version"
        expected = defs.Code(
            name=name,
            description=description,
            tags=tags,
            version=version,
            hyperlink=hyperlink,
            links=[
                defs.Link(
                    defs.CRE(id="123-123", description="gcCD2", name="gcC2"), "Related"
                )
            ],
        )
        graph_node = db.NeoCode(
            name=name,
            description=description,
            tags=tags,
            version=version,
            hyperlink=hyperlink,
            related=[
                db.NeoCRE(external_id="123-123", description="gcCD2", name="gcC2"),
            ],
        )

        self.assertEqual(db.NEO_DB.parse_node(graph_node).todict(), expected.todict())

    def test_neo_db_parse_node_standard(self):
        name = "name"
        description = "description"
        tags = "tags"
        version = "version"
        section = "section"
        sectionID = "sectionID"
        subsection = "subsection"
        hyperlink = "version"
        expected = defs.Standard(
            name=name,
            description=description,
            tags=tags,
            version=version,
            section=section,
            sectionID=sectionID,
            subsection=subsection,
            hyperlink=hyperlink,
            links=[
                defs.Link(
                    defs.CRE(id="123-123", description="gcCD2", name="gcC2"), "Related"
                )
            ],
        )
        graph_node = db.NeoStandard(
            name=name,
            description=description,
            tags=tags,
            version=version,
            section=section,
            section_id=sectionID,
            subsection=subsection,
            hyperlink=hyperlink,
            related=[
                db.NeoCRE(external_id="123-123", description="gcCD2", name="gcC2"),
            ],
        )
        self.assertEqual(db.NEO_DB.parse_node(graph_node).todict(), expected.todict())

    def test_neo_db_parse_node_tool(self):
        name = "name"
        description = "description"
        tags = "tags"
        version = "version"
        section = "section"
        sectionID = "sectionID"
        subsection = "subsection"
        hyperlink = "version"
        tooltype = defs.ToolTypes.Defensive
        expected = defs.Tool(
            name=name,
            tooltype=tooltype,
            description=description,
            tags=tags,
            version=version,
            section=section,
            sectionID=sectionID,
            subsection=subsection,
            hyperlink=hyperlink,
            links=[
                defs.Link(
                    defs.CRE(id="123-123", description="gcCD2", name="gcC2"), "Related"
                )
            ],
        )
        graph_node = db.NeoTool(
            name=name,
            description=description,
            tooltype=tooltype,
            tags=tags,
            version=version,
            section=section,
            section_id=sectionID,
            subsection=subsection,
            hyperlink=hyperlink,
            related=[
                db.NeoCRE(external_id="123-123", description="gcCD2", name="gcC2"),
            ],
        )
        self.assertEqual(db.NEO_DB.parse_node(graph_node).todict(), expected.todict())

    def test_neo_db_parse_node_cre(self):
        name = "name"
        description = "description"
        tags = "tags"
        external_id = "123-123"
        expected = defs.CRE(
            name=name,
            description=description,
            id=external_id,
            tags=tags,
            links=[
                defs.Link(
                    defs.CRE(id="123-123", description="gcCD2", name="gcC2"), "Contains"
                ),
                defs.Link(
                    defs.CRE(id="123-123", description="gcCD3", name="gcC3"), "Contains"
                ),
                defs.Link(
                    defs.Standard(
                        hyperlink="gc3",
                        name="gcS2",
                        section="gc1",
                        subsection="gc2",
                        version="gc1.1.1",
                    ),
                    "Linked To",
                ),
            ],
        )
        graph_node = db.NeoCRE(
            name=name,
            description=description,
            tags=tags,
            external_id=external_id,
            contained_in=[],
            contains=[
                db.NeoCRE(external_id="123-123", description="gcCD2", name="gcC2"),
                db.NeoCRE(external_id="123-123", description="gcCD3", name="gcC3"),
            ],
            linked=[
                db.NeoStandard(
                    hyperlink="gc3",
                    name="gcS2",
                    section="gc1",
                    subsection="gc2",
                    version="gc1.1.1",
                )
            ],
            same_as=[],
            related=[],
            auto_linked_to=[],
        )

        parsed = db.NEO_DB.parse_node(graph_node)
        self.maxDiff = None
        self.assertEqual(parsed.todict(), expected.todict())

    def test_neo_db_parse_node_no_links_cre(self):
        name = "name"
        description = "description"
        tags = "tags"
        external_id = "123-123"
        expected = defs.CRE(
            name=name, description=description, id=external_id, tags=tags, links=[]
        )
        graph_node = db.NeoCRE(
            name=name,
            description=description,
            tags=tags,
            external_id=external_id,
            contained_in=[],
            contains=[
                db.NeoCRE(external_id="123-123", description="gcCD2", name="gcC2"),
                db.NeoCRE(external_id="123-123", description="gcCD3", name="gcC3"),
            ],
            linked=[
                db.NeoStandard(
                    hyperlink="gc3",
                    name="gcS2",
                    section="gc1",
                    subsection="gc2",
                    version="gc1.1.1",
                )
            ],
            same_as=[],
            related=[],
        )

        parsed = db.NEO_DB.parse_node_no_links(graph_node)
        self.maxDiff = None
        self.assertEqual(parsed.todict(), expected.todict())

    def test_neo_db_parse_node_Document(self):
        name = "name"
        id = "id"
        description = "description"
        tags = "tags"
        graph_node = db.NeoDocument(
            name=name,
            document_id=id,
            description=description,
            tags=tags,
        )
        with self.assertRaises(Exception) as cm:
            db.NEO_DB.parse_node(graph_node)

        self.assertEqual(str(cm.exception), "Shouldn't be parsing a NeoDocument")

    def test_neo_db_parse_node_Node(self):
        name = "name"
        id = "id"
        description = "description"
        tags = "tags"
        graph_node = db.NeoNode(
            name=name,
            document_id=id,
            description=description,
            tags=tags,
        )
        with self.assertRaises(Exception) as cm:
            db.NEO_DB.parse_node(graph_node)

        self.assertEqual(str(cm.exception), "Shouldn't be parsing a NeoNode")

    def test_get_embeddings_by_doc_type_paginated(self):
        """Given: a range of embedding for Nodes and a range of embeddings for CREs
        when called with doc_type CRE return the cre embeddings
         when called with doc_type Standard/Tool return the node embeddings"""
        # add cre embeddings
        cre_embeddings = []
        for i in range(0, 10):
            dbca = db.CRE(external_id=f"{i}", description=f"C{i}", name=f"C{i}")
            self.collection.session.add(dbca)
            self.collection.session.commit()

            embeddings = [random.uniform(-1, 1) for e in range(0, 768)]
            embeddings_text = "".join(
                random.choices(string.ascii_uppercase + string.digits, k=100)
            )
            cre_embeddings.append(
                self.collection.add_embedding(
                    db_object=dbca,
                    doctype=defs.Credoctypes.CRE.value,
                    embeddings=embeddings,
                    embedding_text=embeddings_text,
                )
            )

        # add node embeddings
        node_embeddings = []
        for i in range(0, 10):
            dbsa = db.Node(
                subsection=f"4.5.{i}",
                section=f"FooStand-{i}",
                name="BarStand",
                link="https://example.com",
                ntype=defs.Credoctypes.Standard.value,
            )
            self.collection.session.add(dbsa)
            self.collection.session.commit()

            embeddings = [random.uniform(-1, 1) for e in range(0, 768)]
            embeddings_text = "".join(
                random.choices(string.ascii_uppercase + string.digits, k=100)
            )
            ne = self.collection.add_embedding(
                db_object=dbsa,
                doctype=defs.Credoctypes.Standard.value,
                embeddings=embeddings,
                embedding_text=embeddings_text,
            )
            node_embeddings.append(ne)

        (
            cre_emb,
            total_pages,
            curr_page,
        ) = self.collection.get_embeddings_by_doc_type_paginated(
            defs.Credoctypes.CRE.value, page=1, per_page=1
        )
        self.assertNotEqual(list(cre_emb.keys())[0], "")
        self.assertIn(list(cre_emb.keys())[0], list([e.cre_id for e in cre_embeddings]))
        self.assertNotIn(
            list(cre_emb.keys())[0], list([e.node_id for e in cre_embeddings])
        )
        self.assertEqual(total_pages, 10)
        self.assertEqual(curr_page, 1)

        (
            node_emb,
            total_pages,
            curr_page,
        ) = self.collection.get_embeddings_by_doc_type_paginated(
            defs.Credoctypes.Standard.value, page=1, per_page=1
        )
        self.assertNotEqual(list(node_emb.keys())[0], "")
        self.assertIn(
            list(node_emb.keys())[0], list([e.node_id for e in node_embeddings])
        )
        self.assertNotIn(
            list(node_emb.keys())[0], list([e.cre_id for e in cre_embeddings])
        )
        self.assertEqual(total_pages, 10)
        self.assertEqual(curr_page, 1)

        (
            tool_emb,
            total_pages,
            curr_page,
        ) = self.collection.get_embeddings_by_doc_type_paginated(
            defs.Credoctypes.Tool.value, page=1, per_page=1
        )
        self.assertEqual(total_pages, 0)
        self.assertEqual(tool_emb, {})

    def test_get_embeddings_by_doc_type(self):
        """Given: a range of embedding for Nodes and a range of embeddings for CREs
        when called with doc_type CRE return the cre embeddings
         when called with doc_type Standard/Tool return the node embeddings"""
        # add cre embeddings
        cre_embeddings = []
        for i in range(0, 10):
            dbca = db.CRE(external_id=f"{i}", description=f"C{i}", name=f"C{i}")
            self.collection.session.add(dbca)
            self.collection.session.commit()

            embeddings = [random.uniform(-1, 1) for e in range(0, 768)]
            embeddings_text = "".join(
                random.choices(string.ascii_uppercase + string.digits, k=100)
            )
            cre_embeddings.append(
                self.collection.add_embedding(
                    db_object=dbca,
                    doctype=defs.Credoctypes.CRE.value,
                    embeddings=embeddings,
                    embedding_text=embeddings_text,
                )
            )

        # add node embeddings
        node_embeddings = []
        for i in range(0, 10):
            dbsa = db.Node(
                subsection=f"4.5.{i}",
                section=f"FooStand-{i}",
                name="BarStand",
                link="https://example.com",
                ntype=defs.Credoctypes.Standard.value,
            )
            self.collection.session.add(dbsa)
            self.collection.session.commit()

            embeddings = [random.uniform(-1, 1) for e in range(0, 768)]
            embeddings_text = "".join(
                random.choices(string.ascii_uppercase + string.digits, k=100)
            )
            ne = self.collection.add_embedding(
                db_object=dbsa,
                doctype=defs.Credoctypes.Standard.value,
                embeddings=embeddings,
                embedding_text=embeddings_text,
            )
            node_embeddings.append(ne)

        cre_emb = self.collection.get_embeddings_by_doc_type(defs.Credoctypes.CRE.value)
        self.assertNotEqual(list(cre_emb.keys())[0], "")
        self.assertIn(list(cre_emb.keys())[0], list([e.cre_id for e in cre_embeddings]))
        self.assertNotIn(
            list(cre_emb.keys())[0], list([e.node_id for e in cre_embeddings])
        )

        node_emb = self.collection.get_embeddings_by_doc_type(
            defs.Credoctypes.Standard.value
        )
        self.assertNotEqual(list(node_emb.keys())[0], "")
        self.assertIn(
            list(node_emb.keys())[0], list([e.node_id for e in node_embeddings])
        )
        self.assertNotIn(
            list(node_emb.keys())[0], list([e.cre_id for e in cre_embeddings])
        )

        tool_emb = self.collection.get_embeddings_by_doc_type(
            defs.Credoctypes.Tool.value
        )
        self.assertEqual(tool_emb, {})

    def test_delete_all_embeddings(self):
        dbsa = db.Node(
            subsection="",
            section="Sec",
            name="DelEmbTestStd",
            link="https://example.com/x",
            ntype=defs.Credoctypes.Standard.value,
        )
        self.collection.session.add(dbsa)
        self.collection.session.commit()
        embeddings = [random.uniform(-1, 1) for e in range(0, 768)]
        self.collection.add_embedding(
            db_object=dbsa,
            doctype=defs.Credoctypes.Standard.value,
            embeddings=embeddings,
            embedding_text="x",
        )
        self.assertIsNotNone(self.collection.get_embedding(dbsa.id))
        n = self.collection.delete_all_embeddings()
        self.assertGreaterEqual(n, 1)
        self.assertEqual(self.collection.get_embedding(dbsa.id), [])

    def test_add_embedding_rejects_unexpected_dimension(self):
        dbsa = db.Node(
            subsection="",
            section="Sec",
            name="DimGuardStd",
            link="https://example.com/d",
            ntype=defs.Credoctypes.Standard.value,
        )
        self.collection.session.add(dbsa)
        self.collection.session.commit()
        os.environ["CRE_EMBED_EXPECTED_DIM"] = "3"
        try:
            with self.assertRaises(ValueError):
                self.collection.add_embedding(
                    db_object=dbsa,
                    doctype=defs.Credoctypes.Standard.value,
                    embeddings=[0.1, 0.2],
                    embedding_text="x",
                )
        finally:
            os.environ.pop("CRE_EMBED_EXPECTED_DIM", None)

    def test_add_embedding_persists_embedding_contract_metadata(self):
        dbsa = db.Node(
            subsection="",
            section="Sec",
            name="MetaStd",
            link="https://example.com/m",
            ntype=defs.Credoctypes.Standard.value,
        )
        self.collection.session.add(dbsa)
        self.collection.session.commit()
        os.environ["CRE_EMBED_MODEL"] = "openai/text-embedding-3-small"
        try:
            self.collection.add_embedding(
                db_object=dbsa,
                doctype=defs.Credoctypes.Standard.value,
                embeddings=[0.1, 0.2, 0.3],
                embedding_text="x",
            )
            row = self.collection.get_embedding(dbsa.id)[0]
            self.assertEqual(row.embedding_model_id, "openai/text-embedding-3-small")
            self.assertEqual(row.embedding_dim, 3)
        finally:
            os.environ.pop("CRE_EMBED_MODEL", None)

    def test_add_embedding_writes_embedding_vec_literal(self):
        """Vectors are stored only in embedding_vec (#977 option C)."""
        from application.database.pgvector_utils import to_pgvector_literal

        dbsa = db.Node(
            subsection="",
            section="Sec",
            name="DualWriteStd",
            link="https://example.com/dw",
            ntype=defs.Credoctypes.Standard.value,
        )
        self.collection.session.add(dbsa)
        self.collection.session.commit()
        vec = [0.1, 0.2, 0.3]
        self.collection.add_embedding(
            db_object=dbsa,
            doctype=defs.Credoctypes.Standard.value,
            embeddings=vec,
            embedding_text="vec-only",
        )
        row = self.collection.get_embedding(dbsa.id)[0]
        self.assertNotIn("embeddings", type(row).__table__.c)
        self.assertEqual(row.embeddings_content, "vec-only")
        self.assertEqual(row.embedding_vec, to_pgvector_literal(vec))
        self.assertEqual(row.embedding_dim, 3)
        by_type = self.collection.get_embeddings_by_doc_type(
            defs.Credoctypes.Standard.value
        )
        self.assertEqual(by_type[dbsa.id], vec)

    def test_assert_embedding_contract_fails_on_mixed_dimensions(self):
        n1 = db.Node(
            subsection="",
            section="Sec",
            name="D1",
            link="https://example.com/d1",
            ntype=defs.Credoctypes.Standard.value,
        )
        n2 = db.Node(
            subsection="",
            section="Sec",
            name="D2",
            link="https://example.com/d2",
            ntype=defs.Credoctypes.Standard.value,
        )
        self.collection.session.add(n1)
        self.collection.session.add(n2)
        self.collection.session.commit()
        os.environ["CRE_EMBED_MODEL"] = "openai/text-embedding-3-small"
        try:
            self.collection.add_embedding(
                db_object=n1,
                doctype=defs.Credoctypes.Standard.value,
                embeddings=[0.1, 0.2],
                embedding_text="x",
            )
            self.collection.add_embedding(
                db_object=n2,
                doctype=defs.Credoctypes.Standard.value,
                embeddings=[0.1, 0.2, 0.3],
                embedding_text="x",
            )
            with self.assertRaises(RuntimeError):
                self.collection.assert_embedding_contract(
                    expected_model_id="openai/text-embedding-3-small",
                    expected_dim=2,
                )
        finally:
            os.environ.pop("CRE_EMBED_MODEL", None)

    def test_get_standard_names(self):
        for s in ["sa", "sb", "sc", "sd"]:
            for sub in ["suba", "subb", "subc", "subd"]:
                self.collection.add_node(
                    defs.Standard(name=s, section=sub, subsection=sub)
                )
        self.assertCountEqual(
            ["BarStand", "Unlinked", "sa", "sb", "sc", "sd"],
            self.collection.standards(),
        )

    def test_delete_gapanalysis_results_for_deletes_and_logs_count(self):
        node_name = "BarStand"
        key_1 = f"cache-{node_name}-1"
        key_2 = f"cache-{node_name}-2"
        unrelated_key = "cache-unrelated"
        material = '{"result": {"111-111": {"paths": {}}}}'

        # Insert rows directly: add_gap_analysis_result skips empty primary payloads.
        for key in (key_1, key_2, unrelated_key):
            self.collection.session.add(
                db.GapAnalysisResults(cache_key=key, ga_object=material)
            )
        self.collection.session.commit()

        with patch.object(db.logger, "info") as logger_info:
            deleted = self.collection.delete_gapanalysis_results_for(node_name)

        self.assertEqual(2, len(deleted))
        self.assertFalse(self.collection.gap_analysis_exists(key_1))
        self.assertFalse(self.collection.gap_analysis_exists(key_2))
        self.assertTrue(self.collection.gap_analysis_exists(unrelated_key))
        logger_info.assert_any_call(
            "deleted %s gap analysis result objects for node %s", 2, node_name
        )

    def test_all_cres_with_pagination_with_single_digit_cre_ids(self):
        """"""
        cres = []
        nodes = []
        dbcres = []
        dbnodes = []
        sqla.session.remove()
        sqla.drop_all()
        sqla.create_all()
        collection = db.Node_collection()
        for i in range(0, 8):
            if i == 0 or i == 1:
                cres.append(defs.CRE(name=f">> C{i}", id=f"{i}{i}{i}-{i}{i}{i}"))
            else:
                cres.append(defs.CRE(name=f"C{i}", id=f"{i}{i}{i}-{i}{i}{i}"))

            dbcres.append(collection.add_cre(cres[i]))
            nodes.append(defs.Standard(section=f"S{i}", name=f"N{i}"))
            dbnodes.append(collection.add_node(nodes[i]))
            cres[i].add_link(
                defs.Link(document=copy(nodes[i]), ltype=defs.LinkTypes.LinkedTo)
            )
            collection.add_link(
                cre=dbcres[i], node=dbnodes[i], ltype=defs.LinkTypes.LinkedTo
            )

        collection.session.commit()

        paginated_cres, page, total_pages = collection.all_cres_with_pagination(
            page=1, per_page=2
        )
        self.maxDiff = None
        # from pprint import pprint
        # pprint(cres)
        self.assertEqual(paginated_cres, [cres[0], cres[1]])
        self.assertEqual(page, 1)
        self.assertEqual(total_pages, 4)

    def test_all_cres_with_pagination(self):
        """"""
        cres = []
        nodes = []
        dbcres = []
        dbnodes = []
        sqla.session.remove()
        sqla.drop_all()
        sqla.create_all()
        collection = db.Node_collection()
        for i in range(0, 8):
            if i == 0 or i == 1:
                cres.append(defs.CRE(name=f">> C{i}", id=f"{i}{i}{i}-{i}{i}{i}"))
            else:
                cres.append(defs.CRE(name=f"C{i}", id=f"{i}{i}{i}-{i}{i}{i}"))

            dbcres.append(collection.add_cre(cres[i]))
            nodes.append(defs.Standard(section=f"S{i}", name=f"N{i}"))
            dbnodes.append(collection.add_node(nodes[i]))
            cres[i].add_link(
                defs.Link(document=copy(nodes[i]), ltype=defs.LinkTypes.LinkedTo)
            )
            collection.add_link(
                cre=dbcres[i], node=dbnodes[i], ltype=defs.LinkTypes.LinkedTo
            )

        collection.session.commit()

        paginated_cres, page, total_pages = collection.all_cres_with_pagination(
            page=1, per_page=2
        )
        self.maxDiff = None
        self.assertEqual(paginated_cres, [cres[0], cres[1]])
        self.assertEqual(page, 1)
        self.assertEqual(total_pages, 4)

    def test_all_cres_with_pagination_hydrates_full_link_graph(self) -> None:
        """Batch pagination must return the same link graph as get_CREs per CRE."""
        sqla.session.remove()
        sqla.drop_all()
        sqla.create_all()
        collection = db.Node_collection().with_graph()
        parent = defs.CRE(name="Parent", id="100-100")
        child1 = defs.CRE(name="Child1", id="101-101")
        child2 = defs.CRE(name="Child2", id="102-102")
        sibling = defs.CRE(name="Sibling", id="103-103")
        std1 = defs.Standard(name="StdParent", section="SP")
        std2 = defs.Standard(name="StdChild", section="SC")

        db_parent = collection.add_cre(parent)
        db_child1 = collection.add_cre(child1)
        db_child2 = collection.add_cre(child2)
        db_sibling = collection.add_cre(sibling)
        db_std1 = collection.add_node(std1)
        db_std2 = collection.add_node(std2)

        collection.add_internal_link(
            higher=db_parent, lower=db_child1, ltype=defs.LinkTypes.Contains
        )
        collection.add_internal_link(
            higher=db_parent, lower=db_child2, ltype=defs.LinkTypes.Contains
        )
        collection.add_internal_link(
            higher=db_sibling, lower=db_child2, ltype=defs.LinkTypes.Related
        )
        collection.add_link(cre=db_parent, node=db_std1, ltype=defs.LinkTypes.LinkedTo)
        collection.add_link(cre=db_child1, node=db_std2, ltype=defs.LinkTypes.LinkedTo)
        collection.session.commit()

        paginated_cres, page, total_pages = collection.all_cres_with_pagination(
            page=1, per_page=5
        )

        self.assertEqual(page, 1)
        self.assertEqual(total_pages, 1)
        self.assertEqual(4, len(paginated_cres))

        for paginated_cre in paginated_cres:
            expected = collection.get_CREs(external_id=paginated_cre.id)[0]
            expected_dict = expected.todict()
            actual_dict = paginated_cre.todict()
            self.assertEqual(expected_dict["id"], actual_dict["id"])
            self.assertEqual(expected_dict["name"], actual_dict["name"])
            self.assertEqual(
                expected_dict.get("description"), actual_dict.get("description")
            )
            self.assertCountEqual(
                expected_dict.get("links", []), actual_dict.get("links", [])
            )

        child1_paginated = next(c for c in paginated_cres if c.id == "101-101")
        link_types = {link.ltype for link in child1_paginated.links}
        self.assertIn(defs.LinkTypes.PartOf, link_types)
        self.assertIn(defs.LinkTypes.LinkedTo, link_types)

    def test_get_cre_hierarchy(self) -> None:
        # this needs a clean database and a clean graph so reinit everything
        # sqla.session.remove()
        # sqla.drop_all()
        # sqla.create_all()
        collection = self.collection  # db.Node_collection().with_graph()
        # collection.graph.with_graph(graph=nx.DiGraph(), graph_data=[])

        _, inputDocs = export_format_data()
        importItems = []
        for name, items in inputDocs.items():
            for item in items:
                importItems.append(item)
                if name == defs.Credoctypes.CRE:
                    dbitem = collection.add_cre(item)
                else:
                    dbitem = collection.add_node(item)
                for link in item.links:
                    if link.document.doctype == defs.Credoctypes.CRE:
                        linked_item = collection.add_cre(link.document)
                        if item.doctype == defs.Credoctypes.CRE:
                            collection.add_internal_link(
                                dbitem, linked_item, ltype=link.ltype
                            )
                        else:
                            collection.add_link(
                                node=dbitem, cre=linked_item, ltype=link.ltype
                            )
                    else:
                        linked_item = collection.add_node(link.document)
                        if item.doctype == defs.Credoctypes.CRE:
                            collection.add_link(
                                cre=dbitem, node=linked_item, ltype=link.ltype
                            )
                        else:
                            collection.add_internal_link(
                                cre=linked_item, node=dbitem, ltype=link.ltype
                            )
        cres = inputDocs[defs.Credoctypes.CRE]
        c0 = [c for c in cres if c.name == "C0"][0]
        self.assertEqual(collection.get_cre_hierarchy(c0), 0)
        c2 = [c for c in cres if c.name == "C2"][0]
        self.assertEqual(collection.get_cre_hierarchy(c2), 1)
        c3 = [c for c in cres if c.name == "C3"][0]
        self.assertEqual(collection.get_cre_hierarchy(c3), 2)
        c4 = [c for c in cres if c.name == "C4"][0]
        self.assertEqual(collection.get_cre_hierarchy(c4), 3)
        c5 = [c for c in cres if c.name == "C5"][0]
        self.assertEqual(collection.get_cre_hierarchy(c5), 4)
        c6 = [c for c in cres if c.name == "C6"][0]
        self.assertEqual(collection.get_cre_hierarchy(c6), 0)
        c7 = [c for c in cres if c.name == "C7"][0]
        self.assertEqual(collection.get_cre_hierarchy(c7), 0)
        c8 = [c for c in cres if c.name == "C8"][0]
        self.assertEqual(collection.get_cre_hierarchy(c8), 0)
