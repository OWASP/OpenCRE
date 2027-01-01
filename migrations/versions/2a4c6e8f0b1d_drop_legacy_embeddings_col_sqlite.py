"""drop legacy embeddings column on SQLite

Revision ID: 2a4c6e8f0b1d
Revises: f3a91c07d24b
Create Date: 2027-01-01

"""

from alembic import op
import sqlalchemy as sa

revision = "2a4c6e8f0b1d"
down_revision = "f3a91c07d24b"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {c["name"] for c in inspector.get_columns(table)}


def _csv_to_literal(csv: str) -> str:
    s = (csv or "").strip()
    if s.startswith("[") and s.endswith("]"):
        return s
    return f"[{s}]"


def upgrade():
    """Backfill ``embedding_vec`` and drop legacy ``embeddings`` on SQLite.

    PostgreSQL already converts and drops ``embeddings`` in ``c7d8e9f0a1b2``,
    which SQLite skips. ``967016ee10fa`` added a nullable ``embedding_vec``
    column on SQLite without copying legacy CSV values or dropping the old
    NOT NULL column, so inserts that only write ``embedding_vec`` fail.
    """
    conn = op.get_bind()
    if conn.dialect.name != "sqlite":
        return
    if not _column_exists("embeddings", "embeddings"):
        return
    if not _column_exists("embeddings", "embedding_vec"):
        op.add_column(
            "embeddings", sa.Column("embedding_vec", sa.Text(), nullable=True)
        )

    rows = conn.execute(sa.text("""
            SELECT rowid, embeddings
            FROM embeddings
            WHERE embeddings IS NOT NULL
              AND trim(embeddings) <> ''
              AND (embedding_vec IS NULL OR trim(embedding_vec) = '')
            """)).fetchall()
    for rowid, csv in rows:
        conn.execute(
            sa.text("UPDATE embeddings SET embedding_vec = :vec WHERE rowid = :rowid"),
            {"vec": _csv_to_literal(str(csv)), "rowid": rowid},
        )

    missing = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM embeddings "
            "WHERE embedding_vec IS NULL OR trim(embedding_vec) = ''"
        )
    ).scalar()
    if missing:
        raise RuntimeError(
            f"{missing} embeddings row(s) still lack embedding_vec after backfill; "
            "refusing to drop legacy embeddings column"
        )

    with op.batch_alter_table("embeddings") as batch_op:
        batch_op.drop_column("embeddings")


def downgrade():
    """Restore the legacy ``embeddings`` column on SQLite from ``embedding_vec``."""
    conn = op.get_bind()
    if conn.dialect.name != "sqlite":
        return
    if not _column_exists("embeddings", "embeddings"):
        with op.batch_alter_table("embeddings") as batch_op:
            batch_op.add_column(
                sa.Column("embeddings", sa.String(), nullable=False, server_default="")
            )
    if _column_exists("embeddings", "embedding_vec"):
        conn.execute(sa.text("""
                UPDATE embeddings
                SET embeddings = trim(embedding_vec, '[]')
                WHERE embedding_vec IS NOT NULL
                  AND (embeddings IS NULL OR trim(embeddings) = '')
                """))
