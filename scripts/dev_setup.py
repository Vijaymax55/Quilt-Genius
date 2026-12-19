"""LOCAL DEVELOPMENT ONLY. Seeds demo participants so every arm can be tried in a browser.

Creates:
  QDEMO-NEW1          a fresh participant: consent -> pre-test -> survey -> waits for allocation
  QDEMO-0001 .. 0004  ready-to-practise participants, one per arm

The four are allocated through the SAME path as the trial (randomise.py -> sealed CSV ->
import_assignments.py), so the app still has no code path that assigns an arm. Because this
is a dev database, the script prints which demo code got which policy. Never run it against
a trial database: it refuses unless QUILT_ENV=dev.
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.content import sync_to_db  # noqa: E402
from app.db import SessionLocal, now  # noqa: E402
from app.models import Assessment, Participant, SelfReport  # noqa: E402
from scripts.import_assignments import import_file  # noqa: E402
from scripts.randomise import allocate  # noqa: E402

READY = ["QDEMO-0001", "QDEMO-0002", "QDEMO-0003", "QDEMO-0004"]
FRESH = "QDEMO-NEW1"


def main():
    if not settings.is_dev:
        raise SystemExit("dev_setup.py refuses to run unless QUILT_ENV=dev")
    secrets_dir = ROOT / "secrets"
    secrets_dir.mkdir(exist_ok=True)
    with SessionLocal() as db:
        sync_to_db(db)
        for code in READY + [FRESH]:
            if not db.scalar(select(Participant).where(Participant.code == code)):
                db.add(Participant(code=code))
        db.commit()
        for code in READY:
            p = db.scalar(select(Participant).where(Participant.code == code))
            if p.consented_at is None:
                p.consented_at = now()
            if not db.scalar(select(Assessment).where(Assessment.participant_id == p.id, Assessment.kind == "pre")):
                t = now()  # dev shortcut: a blank submitted pre-test so the demo goes straight to practice
                db.add(Assessment(participant_id=p.id, kind="pre", form_id="F1", started_at=t, deadline_at=t + timedelta(minutes=30),
                                  submitted_at=t, max_score=24, auto_score=0, final_score=0, predicted_score=0, postdicted_score=0))
                db.add(SelfReport(participant_id=p.id, instrument="_done", wave="pre", item_key="_done", value=1))
        db.commit()
        unassigned = [c for c in READY if db.scalar(select(Participant).where(Participant.code == c)).arm_code is None]

    if unassigned:
        alloc, _ = allocate([{"code": c, "pre_pct": "0"} for c in unassigned], seed=4242, block_size=4, cut=40)
        path = secrets_dir / "dev_allocation.csv"
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["code", "arm_code", "block_id", "stratum", "allocated_at"])
            w.writeheader()
            w.writerows(alloc)
        if not settings.arm_map_path.exists():
            settings.arm_map_path.parent.mkdir(parents=True, exist_ok=True)
            settings.arm_map_path.write_text(json.dumps({"P1": "A", "P2": "B", "P3": "C", "P4": "D"}, indent=2))
        n, problems = import_file(str(path))
        if problems:
            print("\n".join(problems))

    arm_map = json.loads(settings.arm_map_path.read_text())
    names = {"A": "chat (unconstrained)", "B": "hint ladder, no fading", "C": "hint ladder, fading", "D": "docs only"}
    with SessionLocal() as db:
        print("\nDemo participants (DEV ONLY: this mapping must never be visible in a trial):")
        for code in READY:
            p = db.scalar(select(Participant).where(Participant.code == code))
            print(f"  {code}  {p.arm_code}  ->  {arm_map[p.arm_code]}  {names[arm_map[p.arm_code]]}")
        print(f"  {FRESH}  (fresh: consent, pre-test, survey, then waits for allocation)")


if __name__ == "__main__":
    main()
