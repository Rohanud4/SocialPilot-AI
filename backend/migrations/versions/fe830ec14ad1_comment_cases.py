"""Comment intake, ticket history and per-workspace policy."""

import sqlalchemy as sa
from alembic import op

revision = "fe830ec14ad1"
down_revision = "f53af4812bca"


def upgrade():
    op.add_column("products", sa.Column("details", sa.JSON()))
    op.add_column("ai_settings", sa.Column("comment_policy", sa.JSON()))
    op.create_table(
        "comment_cases",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("context", sa.JSON, nullable=False),
        *(
            sa.Column(k, sa.String)
            for k in (
                "created",
                "updated",
                "kind",
                "category",
                "priority",
                "status",
                "resolved",
                "phone",
                "consent",
            )
        ),
        *(
            sa.Column(
                k,
                sa.Integer,
                sa.ForeignKey(table + ".id"),
                nullable=k not in ("comment", "thread"),
            )
            for k, table in dict(
                comment="comments",
                thread="conversations",
                department="departments",
                lead="leads",
                private_message="messages",
                parent="comment_cases",
            ).items()
        ),
    )
    for k in (
        "created",
        "comment",
        "thread",
        "department",
        "lead",
        "private_message",
        "parent",
    ):
        op.create_index(
            "ix_comment_cases_" + k, "comment_cases", [k], unique=k == "comment"
        )


def downgrade():
    op.drop_column("products", "details")
    op.drop_table("comment_cases")
    op.drop_column("ai_settings", "comment_policy")
