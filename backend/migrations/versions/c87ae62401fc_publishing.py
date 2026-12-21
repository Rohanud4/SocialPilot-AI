"""Persist explicit authorization and recoverable upload sessions."""
from alembic import op
import sqlalchemy as sa

revision = "c87ae62401fc"
down_revision = "a99fddb11ccc"


def upgrade():
    # Old rows deliberately have no authorization, including previously queued jobs.
    op.add_column("published_posts", sa.Column("authorized_at", sa.String()))
    op.add_column("published_posts", sa.Column("upload_session", sa.String()))
    op.add_column("published_posts", sa.Column("facebook_reel", sa.Boolean()))


def downgrade():
    for name in ("facebook_reel", "upload_session", "authorized_at"):
        op.drop_column("published_posts", name)
