"""Analysis export: one tidy CSV per unit of analysis, plus a data dictionary generated from the model comments.

  exports/<date>/learner.csv, attempt.csv, assistance_event.csv, tier_transition.csv, spacing_review.csv, skip.csv,
  gate_attempt.csv, paste_event.csv, judged_response.csv, instrument_response.csv, retention_gap.csv,
  data_dictionary.csv
Withdrawn learners are excluded. No email, password, IP or picture is ever exported; learners appear by pseudo_id.
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.core.models import (AssistanceEvent, Attempt, GateAttempt, InstrumentResponse, JudgedResponse, Learner,  # noqa: E402
                        PasteEvent, RetentionGap, Skip, SpacingReview, TierTransition)

NEVER = {"email", "password_hash", "ip", "profile_image", "to_addr", "current_item_id", "first_name", "last_name", "avatar"}
UNITS = {"attempt": Attempt, "assistance_event": AssistanceEvent, "tier_transition": TierTransition,
         "spacing_review": SpacingReview, "skip": Skip, "gate_attempt": GateAttempt, "paste_event": PasteEvent,
         "judged_response": JudgedResponse, "instrument_response": InstrumentResponse, "retention_gap": RetentionGap}


def export(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts, dictionary = {}, []
    with SessionLocal() as db:
        learners = {l.id: l for l in db.scalars(select(Learner).where(Learner.withdrawn_at.is_(None), Learner.is_admin.is_(False),
                                                                 Learner.consent_version.is_not(None))).all()}  # research use: consented participants only
        lcols = [c for c in Learner.__table__.columns if c.name not in NEVER and c.name != "id"]
        with open(out_dir / "learner.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([c.name for c in lcols])
            for l in learners.values():
                w.writerow([getattr(l, c.name) for c in lcols])
        counts["learner"] = len(learners)
        dictionary += [("learner", c.name, str(c.type), c.comment or "") for c in lcols]
        for unit, cls in UNITS.items():
            cols = [c for c in cls.__table__.columns if c.name not in NEVER]
            rows = db.scalars(select(cls)).all()
            n = 0
            with open(out_dir / f"{unit}.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["pseudo_id" if c.name == "learner_id" else c.name for c in cols])
                for r in rows:
                    lid = getattr(r, "learner_id", None)
                    if lid not in learners:
                        continue
                    w.writerow([learners[lid].pseudo_id if c.name == "learner_id" else getattr(r, c.name) for c in cols])
                    n += 1
            counts[unit] = n
            dictionary += [(unit, "pseudo_id" if c.name == "learner_id" else c.name, str(c.type),
                            "Pseudonymous learner id" if c.name == "learner_id" else (c.comment or "")) for c in cols]
    with open(out_dir / "data_dictionary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "column", "type", "definition"])
        w.writerows(dictionary)
    return counts


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "exports" / date.today().isoformat()
    counts = export(out)
    print(f"wrote {out}: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
