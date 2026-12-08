"""Applying a staged change set creates the CRE links listed in it."""

from cre_logging import get_logger

logger = get_logger(__name__)

import unittest

from application import create_app, sqla
from application.database import db
from application.defs import cre_defs as defs
from application.utils import import_apply, import_diff


class TestImportApplyLinks(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(mode="test")
        self.app_context = self.app.app_context()
        self.app_context.push()
        sqla.create_all()
        self.collection = db.Node_collection()
        self.cre = defs.CRE(id="111-111", name="some cre", description="d")
        self.collection.add_cre(self.cre)

    def tearDown(self) -> None:
        sqla.session.remove()
        sqla.drop_all()
        self.app_context.pop()

    def _std(self, with_link: bool, ltype=defs.LinkTypes.LinkedTo) -> defs.Standard:
        links = [defs.Link(document=self.cre, ltype=ltype)] if with_link else []
        return defs.Standard(
            name="Stdname", section="X", sectionID="1", description="x", links=links
        )

    def _apply(self, previous, new) -> None:
        run = db.create_import_run(source="t", version="v")
        ops = import_diff.diff_to_change_set(import_diff.diff_standards(previous, new))
        db.persist_staged_change_set(
            run_id=run.id, changeset_json=import_diff.change_set_to_json(ops)
        )
        db.update_staged_change_set(run_id=run.id, staging_status="accepted")
        import_apply.apply_changeset(run_id=run.id)

    def _links(self):
        node = sqla.session.query(db.Node).filter(db.Node.name == "Stdname").first()
        return sqla.session.query(db.Links).filter(db.Links.node == node.id).all()

    def test_add_creates_cre_links(self) -> None:
        self._apply([], [self._std(True)])
        links = self._links()
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0].type, defs.LinkTypes.LinkedTo.value)

    def test_add_keeps_the_link_type(self) -> None:
        self._apply([], [self._std(True, defs.LinkTypes.AutomaticallyLinkedTo)])
        self.assertEqual(
            self._links()[0].type, defs.LinkTypes.AutomaticallyLinkedTo.value
        )

    def test_add_skips_unknown_cre(self) -> None:
        unknown = defs.CRE(id="999-999", name="missing cre", description="d")
        std = defs.Standard(
            name="Stdname",
            section="X",
            sectionID="1",
            description="x",
            links=[defs.Link(document=unknown, ltype=defs.LinkTypes.LinkedTo)],
        )
        self._apply([], [std])
        self.assertEqual(self._links(), [])

    def test_modify_adds_and_removes_links(self) -> None:
        self._apply([], [self._std(False)])
        self.assertEqual(self._links(), [])
        self._apply([self._std(False)], [self._std(True)])
        self.assertEqual(len(self._links()), 1)
        self._apply([self._std(True)], [self._std(False)])
        self.assertEqual(self._links(), [])

    def _set_live_type(self, ltype: str) -> None:
        link = self._links()[0]
        link.type = ltype
        sqla.session.commit()

    def test_modify_keeps_unchanged_link_edited_after_staging(self) -> None:
        self._apply([], [self._std(True)])
        self._set_live_type(defs.LinkTypes.AutomaticallyLinkedTo.value)
        changed = self._std(True)
        changed.description = "new description"
        self._apply([self._std(True)], [changed])
        self.assertEqual(
            self._links()[0].type, defs.LinkTypes.AutomaticallyLinkedTo.value
        )

    def test_modify_conflicts_when_changed_link_was_edited_after_staging(self) -> None:
        self._apply([], [self._std(True)])
        self._set_live_type(defs.LinkTypes.AutomaticallyLinkedTo.value)
        with self.assertRaises(import_apply.ApplyConflict):
            self._apply([self._std(True)], [self._std(False)])
        self.assertEqual(len(self._links()), 1)

    def test_add_for_existing_matching_node_still_applies_links(self) -> None:
        self._apply([], [self._std(False)])
        self.assertEqual(self._links(), [])
        self._apply([], [self._std(True)])
        self.assertEqual(len(self._links()), 1)

    def test_modify_accepts_link_already_registered_with_new_type(self) -> None:
        self._apply([], [self._std(True)])
        self._set_live_type(defs.LinkTypes.AutomaticallyLinkedTo.value)
        self._apply(
            [self._std(True)],
            [self._std(True, defs.LinkTypes.AutomaticallyLinkedTo)],
        )
        self.assertEqual(
            self._links()[0].type, defs.LinkTypes.AutomaticallyLinkedTo.value
        )

    def test_add_conflicts_when_live_link_has_different_type(self) -> None:
        self._apply([], [self._std(False)])
        std = self._std(True)
        self._apply([], [self._std(True, defs.LinkTypes.AutomaticallyLinkedTo)])
        with self.assertRaises(import_apply.ApplyConflict):
            self._apply([], [std])


if __name__ == "__main__":
    unittest.main()
