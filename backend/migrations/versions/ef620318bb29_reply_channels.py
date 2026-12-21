"""Per-account verification and automation switches."""

from alembic import op
import sqlalchemy as sa

revision = "ef620318bb29"
down_revision = "d13eb1b8fd24"


def upgrade():
    op.add_column(
        "ai_settings", sa.Column("automation", sa.Boolean(), server_default=sa.false())
    )
    op.create_table(
        "reply_channels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "account", sa.Integer(), sa.ForeignKey("social_accounts.id"), nullable=False
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false()),
        sa.Column("test_event", sa.Integer()),
        *[
            sa.Column(name, sa.String())
            for name in (
                "created",
                "updated",
                "since",
                "verified",
                "test_text",
                "deadline",
                "result",
            )
        ],
        sa.UniqueConstraint("account", "kind"),
    )
    for name in ("account", "created"):
        op.create_index("ix_reply_channels_" + name, "reply_channels", [name])


def downgrade():
    op.drop_table("reply_channels")
    op.drop_column("ai_settings", "automation")
