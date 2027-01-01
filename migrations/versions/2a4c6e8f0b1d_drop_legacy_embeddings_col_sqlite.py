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


def upgrade():
    """Drop the legacy NOT NULL ``embeddings`` column on SQLite.

    PostgreSQL already drops it in ``c7d8e9f0a1b2``, which SQLite skips.
    ``967016ee10fa`` added ``embedding_vec`` on SQLite but left the old
    NOT NULL column behind, so inserts that only write ``embedding_vec`` fail.
    """
    if op.get_bind().dialect.name != "sqlite":
        return
    if _column_exists("embeddings", "embeddings"):
        with op.batch_alter_table("embeddings") as batch_op:
            batch_op.drop_column("embeddings")


def downgrade():
    """Restore the legacy ``embeddings`` column on SQLite."""
    if op.get_bind().dialect.name != "sqlite":
        return
    if not _column_exists("embeddings", "embeddings"):
        with op.batch_alter_table("embeddings") as batch_op:
            batch_op.add_column(
                sa.Column("embeddings", sa.String(), nullable=False, server_default="")
            )
