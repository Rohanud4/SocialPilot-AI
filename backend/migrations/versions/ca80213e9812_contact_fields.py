"""Keep editable contact labels independent from provider identity."""

from alembic import op
import sqlalchemy as sa

revision = "ca80213e9812"
down_revision = "ef620318bb29"


def upgrade():
    for k in ("contact_name", "username"):
        op.add_column("customers", sa.Column(k, sa.String(), server_default=""))


def downgrade():
    for k in ("username", "contact_name"):
        op.drop_column("customers", k)
