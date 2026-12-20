"""One-time-code password reset: attempts counter.

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("password_resets")}
    if "attempts" not in cols:
        with op.batch_alter_table("password_resets") as b:
            b.add_column(sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    with op.batch_alter_table("password_resets") as b:
        b.drop_column("attempts")
