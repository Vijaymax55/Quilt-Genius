"""Reconstruct a learning session from the append-only logs, including every assistance turn, in order.

  python scripts/replay.py <session_id>          print the session timeline
  python scripts/replay.py --learner <pseudo_id> list that learner's sessions
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.core.models import (AssistanceEvent, AssistancePayload, Attempt, LearnSession, Learner, Skip,  # noqa: E402
                        TelemetryEvent, TierTransition)


def reconstruct(db, session_id: int) -> list[dict]:
    s = db.get(LearnSession, session_id)
    if s is None:
        raise KeyError(session_id)
    end = s.last_seen_at
    timeline = []
    for a in db.scalars(select(Attempt).where(Attempt.session_id == session_id)).all():
        timeline.append({"t": a.created_at, "kind": "attempt", "item": a.item_id, "context": a.context, "tier": a.tier,
                         "correct": a.correct, "answer": a.answer_text})
    for e in db.scalars(select(AssistanceEvent).where(AssistanceEvent.session_id == session_id)).all():
        p = db.get(AssistancePayload, e.id)
        timeline.append({"t": e.created_at, "kind": "assistance", "item": e.item_id, "assistance_kind": e.assistance_kind,
                         "trigger": e.trigger, "source": e.source, "tier": e.tier_before, "engaged": e.engaged,
                         "evidence": e.engagement_evidence, "learner_text": p.learner_text if p else None,
                         "text": p.text if p else None})
    for e in db.scalars(select(TelemetryEvent).where(TelemetryEvent.session_id == session_id)).all():
        timeline.append({"t": e.created_at, "kind": "telemetry", "item": e.item_id, "type": e.type, "payload": e.payload_json})
    for k in db.scalars(select(Skip).where(Skip.learner_id == s.learner_id, Skip.created_at >= s.started_at, Skip.created_at <= end)).all():
        timeline.append({"t": k.created_at, "kind": "skip", "item": k.item_id, "tier": k.tier})
    for tt in db.scalars(select(TierTransition).where(TierTransition.learner_id == s.learner_id,
                                                      TierTransition.created_at >= s.started_at, TierTransition.created_at <= end)).all():
        timeline.append({"t": tt.created_at, "kind": "tier", "topic": tt.topic, "from": tt.tier_before, "to": tt.tier_after,
                         "trigger": tt.trigger, "evidence": tt.evidence})
    order = {"tier": 0, "assistance": 1, "telemetry": 2, "attempt": 3, "skip": 4}
    return sorted(timeline, key=lambda r: (r["t"], order[r["kind"]]))


def main() -> int:
    with SessionLocal() as db:
        if len(sys.argv) == 3 and sys.argv[1] == "--learner":
            l = db.scalar(select(Learner).where(Learner.pseudo_id == sys.argv[2]))
            for s in db.scalars(select(LearnSession).where(LearnSession.learner_id == l.id)).all():
                print(s.id, s.started_at, s.last_seen_at)
            return 0
        if len(sys.argv) != 2:
            print(__doc__)
            return 1
        for row in reconstruct(db, int(sys.argv[1])):
            t = row.pop("t")
            print(t.isoformat(timespec="seconds"), row.pop("kind").upper().ljust(10), {k: v for k, v in row.items() if v is not None})
    return 0


if __name__ == "__main__":
    sys.exit(main())
