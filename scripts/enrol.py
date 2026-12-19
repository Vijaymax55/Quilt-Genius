"""Create participant login codes (no names). Names and emails go to the separate identity
store with scripts/identities.py, never into the study database.

Usage:  python scripts/enrol.py --count 20 [--out codes.csv]
"""
from __future__ import annotations

import argparse
import csv
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import Participant  # noqa: E402

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: easy to read aloud and type


def new_code() -> str:
    pick = lambda n: "".join(secrets.choice(ALPHABET) for _ in range(n))
    return f"Q{pick(3)}-{pick(4)}"


def enrol(count: int, db=None) -> list[str]:
    own = db is None
    db = db or SessionLocal()
    codes = []
    try:
        while len(codes) < count:
            c = new_code()
            if db.scalar(select(Participant).where(Participant.code == c)):
                continue
            db.add(Participant(code=c))
            codes.append(c)
        db.commit()
    finally:
        if own:
            db.close()
    return codes


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    codes = enrol(a.count)
    if a.out:
        with open(a.out, "w", newline="") as f:
            csv.writer(f).writerows([["code"]] + [[c] for c in codes])
    print("\n".join(codes))
