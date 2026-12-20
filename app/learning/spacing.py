"""Spaced retrieval. Identical in every arm: part of the platform, not the treatment.

A topic becomes eligible for warm-up review two weeks after it was passed (advanced). Reviews then follow an
expanding ladder of 3 / 7 / 16 / 35 days; a failed review resets the ladder. Each session opens with up to three
due warm-up items, worth coins, framed as a warm-up and never as a test.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.content import Content
from app.core.db import now
from app.core.models import Attempt, SpacingReview

FIRST_REVIEW_DAYS = 14
LADDER = [3, 7, 16, 35]
WARMUP_N = 3


def latest(db: Session, learner_id: int, topic: str) -> SpacingReview | None:
    return db.scalars(select(SpacingReview).where(SpacingReview.learner_id == learner_id, SpacingReview.topic == topic)
                      .order_by(SpacingReview.id.desc()).limit(1)).first()


def on_topic_advanced(db: Session, learner_id: int, topic: str, at=None) -> None:
    if latest(db, learner_id, topic) is None:
        db.add(SpacingReview(learner_id=learner_id, topic=topic, interval_index=0,
                             due_at=(at or now()) + timedelta(days=FIRST_REVIEW_DAYS), result="scheduled"))


def on_review(db: Session, learner_id: int, topic: str, item_id: str, passed: bool) -> None:
    cur = latest(db, learner_id, topic)
    idx = (cur.interval_index + 1) if (cur and passed) else 0
    idx = min(idx, len(LADDER) - 1)
    db.add(SpacingReview(learner_id=learner_id, topic=topic, interval_index=idx,
                         due_at=now() + timedelta(days=LADDER[idx]), result="passed" if passed else "failed",
                         item_id=item_id))


def due_topics(db: Session, learner_id: int, at=None) -> list[str]:
    at = at or now()
    topics = {t for (t,) in db.execute(select(SpacingReview.topic).where(SpacingReview.learner_id == learner_id)).all()}
    due = []
    for t in topics:
        r = latest(db, learner_id, t)
        if r and r.due_at <= at:
            due.append((r.due_at, t))
    return [t for _, t in sorted(due)]


def warmup_items(db: Session, learner_id: int, content: Content, at=None) -> list[str]:
    out = []
    for topic in due_topics(db, learner_id, at)[:WARMUP_N]:
        pool = content.practice_items(topic)
        if not pool:
            continue
        seen = {i for (i,) in db.execute(select(Attempt.item_id).where(Attempt.learner_id == learner_id, Attempt.topic == topic)).all()}
        # prefer an item they have answered before (retrieval), easiest first
        pick = min(pool, key=lambda i: (i["id"] not in seen, i["difficulty"], i["id"]))
        out.append(pick["id"])
    return out
