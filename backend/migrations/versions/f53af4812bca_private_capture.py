"""Add optional private intake state without rewriting existing records."""

from alembic import op
import sqlalchemy as sa

revision = "f53af4812bca"
down_revision = "e716aa38fd12"


def upgrade():
    for table in ("ai_settings", "conversations", "leads"):
        op.add_column(table, sa.Column("capture", sa.JSON(), nullable=True))


def downgrade():
    for table in ("leads", "conversations", "ai_settings"):
        op.drop_column(table, "capture")
