"""The identity store: names and emails, in a SEPARATE database from the study data.

Linked to study data only by participant code. Keep this database on different storage
from the study database (for the trial: a separate encrypted volume or a separate host),
and never include it in exports or backups of the study database.

Usage:
  python scripts/identities.py add QABC-1234 --name "Asha Rao" --email asha@example.org
  python scripts/identities.py lookup QABC-1234
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import DateTime, String, create_engine, select  # noqa: E402
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column  # noqa: E402

load_dotenv(ROOT / ".env")
from app.config import _sqlite_abs  # noqa: E402

URL = _sqlite_abs(os.getenv("QUILT_IDENTITY_DATABASE_URL", "sqlite:///secrets/identities.db"))


class IdBase(DeclarativeBase):
    pass


class Identity(IdBase):
    __tablename__ = "identities"
    participant_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None))


def engine():
    eng = create_engine(URL)
    IdBase.metadata.create_all(eng)
    return eng


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("add")
    a1.add_argument("code")
    a1.add_argument("--name", required=True)
    a1.add_argument("--email", required=True)
    a2 = sub.add_parser("lookup")
    a2.add_argument("code")
    a = ap.parse_args()
    with Session(engine()) as s:
        if a.cmd == "add":
            s.merge(Identity(participant_code=a.code.upper(), name=a.name, email=a.email))
            s.commit()
            print("stored")
        else:
            row = s.scalar(select(Identity).where(Identity.participant_code == a.code.upper()))
            print(f"{row.name} <{row.email}>" if row else "not found")
