"""Store sanitized Page publication evidence without changing post or comment IDs."""

from alembic import op
import sqlalchemy as sa

revision = "e716aa38fd12"
down_revision = "dcf502123d72"


def upgrade():
    op.add_column(
        "published_posts", sa.Column("facebook_evidence", sa.JSON(), nullable=True)
    )


def downgrade():
    op.drop_column("published_posts", "facebook_evidence")
