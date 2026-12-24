"""Question difficulty and learner ability, learned from answers (Elo).

Revision ID: 0006
Revises: 0005
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    from app.core.models import DifficultyUpdate
    DifficultyUpdate.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table("difficulty_updates")
