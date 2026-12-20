"""Stratified sample of judged responses for human coding and inter-rater reliability.
Strata: item x SOLO level assigned by the judge. Output CSV hides the judge's level from coders
(it is kept in a separate key file).   Usage: python scripts/export_judge_sample.py [per_stratum=5] [out_dir]
"""
from __future__ import annotations

import csv
import random
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.core.models import JudgedResponse, Learner  # noqa: E402


def main() -> int:
    per = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent / "exports" / f"judge-sample-{date.today()}"
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(20261220)
    with SessionLocal() as db:
        withdrawn = {l.id for l in db.scalars(select(Learner).where(Learner.withdrawn_at.is_not(None))).all()}
        rows = [r for r in db.scalars(select(JudgedResponse).where(JudgedResponse.cached.is_(False))).all() if r.learner_id not in withdrawn]
    strata: dict[tuple, list] = {}
    for r in rows:
        strata.setdefault((r.item_id, r.solo_level), []).append(r)
    sample = []
    for _, rs in sorted(strata.items()):
        sample += rng.sample(rs, min(per, len(rs)))
    rng.shuffle(sample)
    with open(out / "to_code.csv", "w", newline="") as f, open(out / "key.csv", "w", newline="") as k:
        w, wk = csv.writer(f), csv.writer(k)
        w.writerow(["sample_id", "item_id", "field", "learner_text", "human_solo_level"])
        wk.writerow(["sample_id", "judged_response_id", "judge_solo_level", "model", "prompt_version", "rubric_version"])
        for i, r in enumerate(sample, 1):
            w.writerow([i, r.item_id, r.field, r.raw_text, ""])
            wk.writerow([i, r.id, r.solo_level, r.model, r.prompt_version, r.rubric_version])
    print(f"sampled {len(sample)} of {len(rows)} into {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
