"""Quilt v2 schema: learners, append-only research tables, assistance event log.

The v1 tables (0001/0002) are left in place untouched; v2 uses its own table names.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _tables():
    from app.core import models
    from app.core.db import Base
    names = {mp.class_.__tablename__ for mp in Base.registry.mappers}
    return [t for n, t in Base.metadata.tables.items() if n in names], models


def upgrade():
    tables, models = _tables()
    bind = op.get_bind()
    from app.core.db import Base
    Base.metadata.create_all(bind, tables=tables, checkfirst=True)
    if bind.dialect.name == "postgresql":
        op.execute("""
        CREATE OR REPLACE FUNCTION quilt_append_only() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$ LANGUAGE plpgsql;""")
        for cls in models.APPEND_ONLY:
            t = cls.__tablename__
            ops = "DELETE" if t == "assistance_events" else "UPDATE OR DELETE"
            op.execute(f"CREATE TRIGGER {t}_append_only BEFORE {ops} ON {t} FOR EACH ROW EXECUTE FUNCTION quilt_append_only();")


def downgrade():
    tables, _ = _tables()
    from app.core.db import Base
    Base.metadata.drop_all(op.get_bind(), tables=tables, checkfirst=True)
