"""Operational (not OSF) export for the randomiser: `code,pre_pct` for every participant who
has submitted the pre-test and has no arm yet. Contains login codes: hand it only to the
person who runs scripts/randomise.py.

Usage:  python scripts/pre_scores.py --out pre_scores.csv
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import Assessment, Participant  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with SessionLocal() as db, open(a.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["code", "pre_pct"])
        n = 0
        q = select(Participant, Assessment).join(Assessment, Assessment.participant_id == Participant.id).where(
            Assessment.kind == "pre", Assessment.submitted_at.is_not(None), Participant.arm_code.is_(None),
            Participant.withdrawn_at.is_(None))
        for p, asmt in db.execute(q):
            w.writerow([p.code, round(100 * (asmt.final_score or 0) / asmt.max_score, 1)])
            n += 1
    print(f"wrote {n} row(s) to {a.out}")
