"""Store imported response guidance."""
import sqlalchemy as sa
from alembic import op

revision = "a31f45c901de"
down_revision = "ff43e8ca12bc"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "response_examples",
        sa.Column("id", sa.Integer(), primary_key=True),
        *[sa.Column(k, sa.String()) for k in (
            "created", "updated", "source_id", "message", "language", "intent",
            "sentiment", "reply", "action", "department", "channel"
        )],
        *[sa.Column(k, sa.Boolean()) for k in (
            "requires_live_data", "moderation_review", "auto_delete"
        )],
    )
    for key in ("created", "updated", "source_id", "language", "intent"):
        op.create_index("ix_response_examples_" + key, "response_examples", [key],
                        unique=key == "source_id")


def downgrade():
    op.drop_table("response_examples")
