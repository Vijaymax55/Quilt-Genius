"""Import the sealed allocation table written by scripts/randomise.py.

Records the file's sha256 on every row. An existing assignment is never changed:
re-importing a participant who already has an arm is refused, so the allocation
cannot drift once delivery has started. Quilt itself has no code path that assigns an arm.

Usage:  python scripts/import_assignments.py allocation.csv
"""
from __future__ import annotations

import csv
import hashlib
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import Assignment, Participant  # noqa: E402


def import_file(path: str, db=None) -> tuple[int, list[str]]:
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    rows = list(csv.DictReader(raw.decode().splitlines()))
    own = db is None
    db = db or SessionLocal()
    problems, n = [], 0
    try:
        for r in rows:
            p = db.scalar(select(Participant).where(Participant.code == r["code"].strip().upper()))
            if p is None:
                problems.append(f"{r['code']}: no such participant")
                continue
            if r["arm_code"] not in {"P1", "P2", "P3", "P4"}:
                problems.append(f"{r['code']}: bad arm code {r['arm_code']!r}")
                continue
            existing = db.scalar(select(Assignment).where(Assignment.participant_id == p.id))
            if existing:
                if existing.arm_code != r["arm_code"]:
                    problems.append(f"{r['code']}: already sealed as {existing.arm_code}; refusing to change")
                continue
            db.add(Assignment(participant_id=p.id, arm_code=r["arm_code"], block_id=r["block_id"],
                              allocated_at=datetime.fromisoformat(r["allocated_at"]), source_file_hash=digest))
            p.arm_code, p.stratum = r["arm_code"], r.get("stratum")
            n += 1
        db.commit()
    finally:
        if own:
            db.close()
    return n, problems


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    n, problems = import_file(sys.argv[1])
    print(f"imported {n} assignment(s) from {sys.argv[1]}")
    for line in problems:
        print("  -", line)
    sys.exit(1 if problems else 0)
