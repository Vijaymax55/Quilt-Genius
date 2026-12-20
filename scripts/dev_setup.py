"""DEV ONLY: seed demo learners, fully onboarded, one per arm.
  a@demo.quilt (Arm A), b@demo.quilt (Arm B), c@demo.quilt (Arm C, assessment-only).  Password: quilt-demo-pass
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.accounts import auth  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.models import Learner  # noqa: E402

PASSWORD = "quilt-demo-pass"
DEMO = [("a@demo.quilt", "A", "cat", "Pip"), ("b@demo.quilt", "B", "muse", "Juniper"), ("c@demo.quilt", "C", None, None)]


def main() -> int:
    if not settings.is_dev:
        print("refusing: QUILT_ENV is not dev")
        return 1
    with SessionLocal() as db:
        for email, arm, sp, name in DEMO:
            if db.scalar(select(Learner).where(Learner.email == email)):
                print(f"exists  {email}")
                continue
            l = auth.create_learner(db, email, PASSWORD)
            auth.record_consent(db, l, "127.0.0.1")
            l.profile_json = {"role": "demo", "sector": "demo", "years_experience": "6-10", "prior_programming": "none",
                              "ai_use_frequency": "weekly", "hours_per_week": "3-5"}
            l.arm, l.stratum = arm, auth.stratum_of(l.profile_json)
            l.pet_species, l.pet_name = sp, name
            l.onboarding_step = 7 if arm != "C" else 4
            l.entry_module = "M0"
            print(f"created {email}  arm {arm}  password {PASSWORD}")
        db.commit()
    print(f"open http://{settings.host}:{settings.port}/login")
    return 0


if __name__ == "__main__":
    sys.exit(main())
