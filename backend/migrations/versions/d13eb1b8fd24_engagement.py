"""Independent reply policies and delivery receipts."""

import sqlalchemy as sa
from alembic import op

revision = "d13eb1b8fd24"
down_revision = "c87ae62401fc"
columns = {
    "ai_settings": ["auto_comments", "auto_dms"],
    "messages": ["reply_key", "error"],
    "moderation_logs": ["authorized", "result"],
    "comments": ["visibility"],
}


def upgrade():
    for table, names in columns.items():
        for name in names:
            flag = name in ("auto_comments", "auto_dms", "authorized")
            op.add_column(
                table,
                sa.Column(
                    name,
                    sa.Boolean() if flag else sa.String(),
                    server_default=sa.false() if flag else None,
                ),
            )
    op.create_index("ix_messages_reply_key", "messages", ["reply_key"], unique=True)
    op.execute(
        "UPDATE comments SET visibility=CASE WHEN status IN ('Hidden','Deleted') THEN status ELSE 'Visible' END"
    )


def downgrade():
    op.drop_index("ix_messages_reply_key", table_name="messages")
    for table, names in columns.items():
        for name in names:
            op.drop_column(table, name)
