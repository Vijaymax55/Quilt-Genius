"""Profile names, built-in avatars, optional research participation.

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

NEW = [("first_name", sa.String(60), None), ("last_name", sa.String(60), None),
       ("avatar", sa.String(10), "m"), ("research_choice", sa.String(10), None)]


def upgrade():
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("learners")}
    with op.batch_alter_table("learners") as b:
        for name, typ, default in NEW:
            if name not in cols:
                b.add_column(sa.Column(name, typ, nullable=default is None, server_default=default))
    # learners who agreed under the old (mandatory) flow count as having joined
    op.execute("UPDATE learners SET research_choice = 'joined' WHERE consent_version IS NOT NULL AND research_choice IS NULL")


def downgrade():
    with op.batch_alter_table("learners") as b:
        for name, _, _ in NEW:
            b.drop_column(name)
