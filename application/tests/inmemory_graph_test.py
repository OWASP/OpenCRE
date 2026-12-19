from cre_logging import get_logger

logger = get_logger(__name__)

import unittest
import networkx as nx
from application.defs import cre_defs as defs
from application.database.inmemory_graph import CRE_Graph


class TestCreDefs(unittest.TestCase):
    def test_add_edge(self) -> None:
        cre1 = defs.CRE(name="c1", id="111-111")
        cre2 = defs.CRE(name="c2", id="111-112")
        cre3 = defs.CRE(name="c3", id="111-113")

        g = CRE_Graph()
        g.with_graph(graph=nx.DiGraph(), graph_data=[])
        g.add_cre(cre1)
        g.add_cre(cre2)
        g.add_cre(cre3)

        g.add_link(cre1, defs.Link(document=cre2, ltype=defs.LinkTypes.Contains))
        g.add_link(cre2, defs.Link(document=cre3, ltype=defs.LinkTypes.Contains))
        self.maxDiff = None
        self.assertDictEqual(
            nx.to_dict_of_dicts(g.get_raw_graph()),
            {
                "CRE: 111-111": {
                    "CRE: 111-112": {"ltype": defs.LinkTypes.Contains.value}
                },
                "CRE: 111-112": {
                    "CRE: 111-113": {"ltype": defs.LinkTypes.Contains.value}
                },
                "CRE: 111-113": {},
            },
        )

        g.add_link(
            cre3,
            defs.Link(
                document=defs.CRE(name="c4", id="111-114"), ltype=defs.LinkTypes.PartOf
            ),
        )
        g.add_link(
            cre2,
            defs.Link(
                document=defs.CRE(name="c4", id="111-114"), ltype=defs.LinkTypes.PartOf
            ),
        )

        self.assertDictEqual(
            nx.to_dict_of_dicts(g.get_raw_graph()),
            {
                "CRE: 111-111": {
                    "CRE: 111-112": {"ltype": defs.LinkTypes.Contains.value}
                },
                "CRE: 111-112": {
                    "CRE: 111-113": {"ltype": defs.LinkTypes.Contains.value}
                },
                "CRE: 111-113": {},
                "CRE: 111-114": {
                    "CRE: 111-112": {"ltype": defs.LinkTypes.Contains.value},
                    "CRE: 111-113": {"ltype": defs.LinkTypes.Contains.value},
                },
            },
        )

        s1 = defs.Standard(name="s1", section="s1 section")
        g.add_link(
            cre1,
            defs.Link(
                document=s1,
                ltype=defs.LinkTypes.LinkedTo,
            ),
        )
        s2 = defs.Standard(name="s2", section="s2 section")
        g.add_link(
            cre1,
            defs.Link(
                document=s2,
                ltype=defs.LinkTypes.AutomaticallyLinkedTo,
            ),
        )

        self.assertDictEqual(
            nx.to_dict_of_dicts(g.get_raw_graph()),
            {
                "CRE: 111-111": {
                    "CRE: 111-112": {"ltype": defs.LinkTypes.Contains.value},
                    f"Node: {s2.id}": {
                        "ltype": defs.LinkTypes.AutomaticallyLinkedTo.value
                    },
                    f"Node: {s1.id}": {"ltype": defs.LinkTypes.LinkedTo.value},
                },
                "CRE: 111-112": {
                    "CRE: 111-113": {"ltype": defs.LinkTypes.Contains.value}
                },
                "CRE: 111-113": {},
                "CRE: 111-114": {
                    "CRE: 111-112": {"ltype": defs.LinkTypes.Contains.value},
                    "CRE: 111-113": {"ltype": defs.LinkTypes.Contains.value},
                },
                "Node: s1:s1 section": {},
                "Node: s2:s2 section": {},
            },
        )

    def test_introduces_cycle(self) -> None:
        cre1 = defs.CRE(name="c1", id="111-111")
        cre2 = defs.CRE(name="c2", id="111-112")
        cre3 = defs.CRE(name="c3", id="111-113")

        g = CRE_Graph()
        g.with_graph(graph=nx.DiGraph(), graph_data=[])
        g.add_cre(cre1)
        g.add_cre(cre2)
        g.add_cre(cre3)

        g.add_link(cre1, defs.Link(document=cre2, ltype=defs.LinkTypes.Contains))
        g.add_link(cre2, defs.Link(document=cre3, ltype=defs.LinkTypes.Contains))

        self.assertIsNone(g.has_cycle())

        # cre -> cre cycle tests
        self.assertTrue(
            g.introduces_cycle(
                cre3, defs.Link(document=cre1, ltype=defs.LinkTypes.Contains)
            )
        )
        self.assertFalse(
            g.introduces_cycle(
                cre3, defs.Link(document=cre1, ltype=defs.LinkTypes.PartOf)
            )
        )
        self.assertFalse(
            g.introduces_cycle(
                cre1, defs.Link(document=cre3, ltype=defs.LinkTypes.Contains)
            )
        )
        self.assertFalse(
            g.introduces_cycle(
                cre1, defs.Link(document=cre3, ltype=defs.LinkTypes.Related)
            )
        )

        # cre -> node cycle tests, essentially, we cannot have nodes with cycles
        node1 = defs.Standard(name="s1", section="section1", sectionID="sectionid1")
        g.add_link(cre2, defs.Link(document=node1, ltype=defs.LinkTypes.LinkedTo))
        self.assertFalse(
            g.introduces_cycle(
                cre1, defs.Link(document=node1, ltype=defs.LinkTypes.LinkedTo)
            )
        )
        self.assertFalse(
            g.introduces_cycle(
                cre1,
                defs.Link(document=node1, ltype=defs.LinkTypes.AutomaticallyLinkedTo),
            )
        )

    def test_related_links_do_not_block_contains_links(self) -> None:
        # Graph from the upstream sync report: Contains links form the hierarchy,
        # while Related links were stored in one direction and must not be
        # mistaken for hierarchy edges when checking for cycles.
        cre1 = defs.CRE(name="c1", id="473-177")
        cre2 = defs.CRE(name="c2", id="307-507")
        cre3 = defs.CRE(name="c3", id="613-285")
        cre4 = defs.CRE(name="c4", id="613-286")
        cre5 = defs.CRE(name="c5", id="053-751")

        g = CRE_Graph()
        g.with_graph(graph=nx.DiGraph(), graph_data=[])
        for cre in (cre1, cre2, cre3, cre4, cre5):
            g.add_cre(cre)

        g.add_link(cre1, defs.Link(document=cre2, ltype=defs.LinkTypes.Contains))
        g.add_link(cre2, defs.Link(document=cre3, ltype=defs.LinkTypes.Related))
        g.add_link(cre3, defs.Link(document=cre4, ltype=defs.LinkTypes.Contains))
        g.add_link(cre5, defs.Link(document=cre1, ltype=defs.LinkTypes.Related))

        # This link closes a cycle only when Related links are counted.
        self.assertIsNone(
            g.introduces_cycle(
                cre4, defs.Link(document=cre5, ltype=defs.LinkTypes.Contains)
            )
        )
        g.add_link(cre4, defs.Link(document=cre5, ltype=defs.LinkTypes.Contains))
        self.assertEqual(
            g.get_raw_graph().get_edge_data("CRE: 613-286", "CRE: 053-751"),
            {"ltype": defs.LinkTypes.Contains.value},
        )

        # Real Contains cycles are still detected.
        self.assertTrue(
            g.introduces_cycle(
                cre5, defs.Link(document=cre3, ltype=defs.LinkTypes.Contains)
            )
        )
