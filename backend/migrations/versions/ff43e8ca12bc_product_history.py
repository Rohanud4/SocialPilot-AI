"""Link each unique inbound event to its sales or complaint history."""

import sqlalchemy as sa
from alembic import op

revision = "ff43e8ca12bc"
down_revision = "fe830ec14ad1"

links = [
    ("customers", "verified_root", "customers"),
    ("messages", "interest_lead", "leads"),
    ("messages", "interest_product", "products"),
]


def upgrade():
    for table, col, target in links:
        if op.get_bind().dialect.name == "sqlite":
            op.execute(
                f"ALTER TABLE {table} ADD COLUMN {col} INTEGER REFERENCES {target}(id)"
            )
        else:
            op.add_column(
                table, sa.Column(col, sa.Integer, sa.ForeignKey(target + ".id"))
            )
        op.create_index("ix_" + table + "_" + col, table, [col])
    for col in ("interest_consent", "post_url"):
        op.add_column("messages", sa.Column(col, sa.String))
    op.execute("""UPDATE messages SET interest_lead=(SELECT id FROM leads WHERE leads.event=messages.event)
        WHERE sender='Customer' AND event IN (SELECT event FROM leads)""")
    op.execute("""UPDATE messages SET interest_lead=(SELECT cc.lead FROM comment_cases cc
        JOIN comments c ON c.id=cc.comment WHERE c.message=messages.id)
        WHERE interest_lead IS NULL AND id IN (SELECT message FROM comments)""")
    op.execute("""UPDATE messages SET interest_product=COALESCE(
        (SELECT product FROM comments WHERE comments.message=messages.id),
        (SELECT product FROM leads WHERE leads.id=messages.interest_lead))
        WHERE sender='Customer'""")


def downgrade():
    for col in ("interest_consent", "post_url"):
        op.drop_column("messages", col)
    for table, col, target in reversed(links):
        op.drop_index("ix_" + table + "_" + col, table_name=table)
        op.drop_column(table, col)
