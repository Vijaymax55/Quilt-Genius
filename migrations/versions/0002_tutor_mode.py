"""tutor mode: learner group, guardian consent, difficulty, coins, adaptive level

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("participants") as b:
        b.add_column(sa.Column("learner_group", sa.String(12), nullable=True, comment="Tutor mode: 'school' or 'adult' (self-reported at sign-up)"))
        b.add_column(sa.Column("guardian_consent", sa.Boolean(), nullable=False, server_default=sa.false(), comment="Tutor mode: a parent or guardian confirmed consent (required for school learners)"))
    with op.batch_alter_table("attempts") as b:
        b.add_column(sa.Column("difficulty", sa.Integer(), nullable=False, server_default="1", comment="Difficulty of the problem within its topic (1 = easiest)"))
        b.add_column(sa.Column("coins", sa.Integer(), nullable=False, server_default="0", comment="Tutor mode: super coins earned by the passing submission"))
    with op.batch_alter_table("concept_state") as b:
        b.add_column(sa.Column("level", sa.Integer(), nullable=False, server_default="1", comment="Tutor mode: current target difficulty in this topic (adapts to accuracy)"))


def downgrade():
    with op.batch_alter_table("concept_state") as b:
        b.drop_column("level")
    with op.batch_alter_table("attempts") as b:
        b.drop_column("coins")
        b.drop_column("difficulty")
    with op.batch_alter_table("participants") as b:
        b.drop_column("guardian_consent")
        b.drop_column("learner_group")
