"""Randomisation audit. Allocation itself happens server-side after the pre-test (app/auth.py: randomise):
stratified (prior programming exposure x prior AI-tool use) permuted blocks of 4, A/B, seeded from the secret key
so it can be re-derived for audit. This script prints the allocation balance per stratum; it never reveals
arms to anyone running the app, and it is for the trial statistician only.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import Learner  # noqa: E402


def main() -> int:
    with SessionLocal() as db:
        rows = db.execute(select(Learner.stratum, Learner.arm).where(Learner.arm.in_(("A", "B")))).all()
    c = Counter(rows)
    for stratum in sorted({s for s, _ in rows if s}):
        a, b = c[(stratum, "A")], c[(stratum, "B")]
        print(f"{stratum:20s} A={a:4d} B={b:4d} imbalance={abs(a - b)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
