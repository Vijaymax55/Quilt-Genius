"""Companion vitals: the pet's memory, energy and appetite, computed from the learner's real progress.

    memory  average effective mastery over the topics practised (mastery decays with time since the last success)
    energy  accuracy over the last ten practice answers
    tummy   full when no review is due; each due review topic empties it a little (reviews "feed" the pet)

`mood` is the expression the companion greets the learner with: unwell after a week away (forgetting made visible),
hungry when reviews are due, sad after a run of misses, celebrating a strong streak, otherwise a wave.
Pure reads; nothing is written.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import now
from app.core.models import Attempt
from app.learning import spacing
from app.learning.adaptive import effective_mastery

PRACTICE = ("practice", "warmup", "interleave")


def vitals(db: Session, learner_id: int) -> dict:
    topics = [t for (t,) in db.execute(select(Attempt.topic).where(Attempt.learner_id == learner_id,
                                                                   Attempt.context.in_(PRACTICE)).distinct()).all()]
    memory = sum(effective_mastery(db, learner_id, t) for t in topics) / len(topics) if topics else 0.6
    recent = db.scalars(select(Attempt.correct).where(Attempt.learner_id == learner_id, Attempt.context.in_(PRACTICE))
                        .order_by(Attempt.id.desc()).limit(10)).all()
    energy = sum(recent) / len(recent) if recent else 0.75
    due = len(spacing.due_topics(db, learner_id))
    tummy = max(0.15, 1 - 0.25 * due)
    last = db.scalar(select(func.max(Attempt.created_at)).where(Attempt.learner_id == learner_id))
    days_away = int((now() - last).total_seconds() // 86400) if last else 0
    streak = 0
    for c in recent:
        if not c:
            break
        streak += 1
    if days_away >= 7:
        mood = "sick"
    elif due:
        mood = "hungry"
    elif len(recent) >= 6 and energy < 0.35:
        mood = "sad"
    elif streak >= 5:
        mood = "celebrate"
    else:
        mood = "wave"
    return {"memory": round(memory, 3), "energy": round(energy, 3), "tummy": round(tummy, 3), "due": due,
            "days_away": days_away, "streak": streak, "answered": len(recent), "mood": mood}
