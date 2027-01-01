"""Tests for SQLite migration dropping the legacy ``embeddings`` column."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "migrations"
    / "versions"
    / "2a4c6e8f0b1d_drop_legacy_embeddings_col_sqlite.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "drop_legacy_embeddings", MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DropLegacyEmbeddingsColumnSqliteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.sqlite"
        self.engine = sa.create_engine(f"sqlite:///{self.db_path}")
        with self.engine.begin() as conn:
            conn.execute(sa.text("""
                    CREATE TABLE embeddings (
                        id VARCHAR NOT NULL PRIMARY KEY,
                        embeddings VARCHAR NOT NULL,
                        doc_type VARCHAR NOT NULL,
                        cre_id VARCHAR,
                        node_id VARCHAR,
                        embeddings_content VARCHAR,
                        embeddings_url VARCHAR,
                        embedding_model_id VARCHAR,
                        embedding_dim INTEGER,
                        embedding_vec TEXT
                    )
                    """))
        self.migration = _load_migration()

    def tearDown(self):
        self.engine.dispose()
        self.tmp.cleanup()

    def _run(self, fn):
        with self.engine.begin() as conn:
            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                fn()

    def _columns(self):
        return {c["name"] for c in sa.inspect(self.engine).get_columns("embeddings")}

    def test_insert_fails_before_upgrade_and_succeeds_after(self):
        with self.assertRaises(sa.exc.IntegrityError):
            with self.engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "INSERT INTO embeddings (id, doc_type, embedding_vec) "
                        "VALUES ('x', 'CRE', '[1.0]')"
                    )
                )

        self._run(self.migration.upgrade)
        self.assertNotIn("embeddings", self._columns())

        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO embeddings (id, doc_type, embedding_vec) "
                    "VALUES ('x', 'CRE', '[1.0]')"
                )
            )
            row = conn.execute(
                sa.text("SELECT id, doc_type, embedding_vec FROM embeddings")
            ).fetchone()
        self.assertEqual(tuple(row), ("x", "CRE", "[1.0]"))

    def test_upgrade_backfills_missing_vec_and_preserves_existing(self):
        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO embeddings (id, embeddings, doc_type, embedding_vec) "
                    "VALUES "
                    "('csv', '1.0,2.0', 'CRE', NULL), "
                    "('bracketed', '[3.0,4.0]', 'CRE', ''), "
                    "('keep', '5.0,6.0', 'CRE', '[9.0,10.0]')"
                )
            )

        self._run(self.migration.upgrade)
        self.assertNotIn("embeddings", self._columns())

        with self.engine.begin() as conn:
            rows = dict(
                conn.execute(
                    sa.text("SELECT id, embedding_vec FROM embeddings")
                ).fetchall()
            )
        self.assertEqual(
            rows,
            {
                "csv": "[1.0,2.0]",
                "bracketed": "[3.0,4.0]",
                "keep": "[9.0,10.0]",
            },
        )

    def test_upgrade_aborts_if_row_remains_unconverted(self):
        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO embeddings (id, embeddings, doc_type, embedding_vec) "
                    "VALUES ('bad', '   ', 'CRE', NULL)"
                )
            )

        with self.assertRaises(RuntimeError):
            self._run(self.migration.upgrade)

        self.assertIn("embeddings", self._columns())

    def test_downgrade_restores_legacy_csv_values(self):
        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO embeddings (id, embeddings, doc_type, embedding_vec) "
                    "VALUES ('a', '1.0,2.0', 'CRE', NULL), ('b', '3.0,4.0', 'CRE', '[3.0,4.0]')"
                )
            )

        self._run(self.migration.upgrade)
        self.assertNotIn("embeddings", self._columns())

        self._run(self.migration.downgrade)
        self.assertIn("embeddings", self._columns())

        with self.engine.begin() as conn:
            rows = dict(
                conn.execute(
                    sa.text("SELECT id, embeddings FROM embeddings")
                ).fetchall()
            )
        self.assertEqual(rows, {"a": "1.0,2.0", "b": "3.0,4.0"})

    def test_upgrade_is_idempotent_and_downgrade_restores_column(self):
        self._run(self.migration.upgrade)
        self._run(self.migration.upgrade)
        self.assertNotIn("embeddings", self._columns())

        self._run(self.migration.downgrade)
        self.assertIn("embeddings", self._columns())

        self._run(self.migration.upgrade)
        self.assertNotIn("embeddings", self._columns())


if __name__ == "__main__":
    unittest.main()
