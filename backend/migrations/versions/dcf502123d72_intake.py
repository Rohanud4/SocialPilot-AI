"""Preserve customer wording independently of the product catalog."""

from alembic import op
import sqlalchemy as sa

revision = "dcf502123d72"
down_revision = "ca80213e9812"


def upgrade():
    for table in ("conversations", "leads"):
        for key in ("summary", "product_text"):
            op.add_column(table, sa.Column(key, sa.String(), server_default=""))
    op.add_column(
        "conversations", sa.Column("intake", sa.String(), server_default="New inquiry")
    )


def downgrade():
    op.drop_column("conversations", "intake")
    for table in ("conversations", "leads"):
        for key in ("summary", "product_text"):
            op.drop_column(table, key)
