"""The learner's "today" view: daily goal, reviews due, activity calendar and where to pick up.

Pure reads over existing records (attempts, spacing reviews, the curriculum); nothing is written and no learning
policy is consulted. Used by the learning screen (goal ring) and the Progress dashboard.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import now
from app.core.models import Attempt
from app.learning import spacing

DAILY_GOAL = 10                       # practice answers a day
PRACTICE = ("practice", "warmup", "interleave")
CALENDAR_WEEKS = 26


def done_today(db: Session, learner_id: int) -> int:
    day_start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.count(Attempt.id)).where(Attempt.learner_id == learner_id, Attempt.created_at >= day_start,
                                                          Attempt.context.in_(PRACTICE))) or 0


def activity(db: Session, learner_id: int, weeks: int = CALENDAR_WEEKS) -> list[list[dict]]:
    """Answers per day for the last `weeks` weeks, as columns of 7 days (Monday first), oldest week first."""
    today = now().date()
    start = today - timedelta(days=today.weekday() + 7 * (weeks - 1))
    rows = db.execute(select(func.date(Attempt.created_at), func.count(Attempt.id))
                      .where(Attempt.learner_id == learner_id, Attempt.created_at >= start, Attempt.assessment_id.is_(None))
                      .group_by(func.date(Attempt.created_at))).all()
    counts = {str(d): n for d, n in rows}
    cols = []
    for w in range(weeks):
        col = []
        for d in range(7):
            day = start + timedelta(days=7 * w + d)
            n = counts.get(day.isoformat(), 0)
            level = 0 if n == 0 else 1 if n < 5 else 2 if n < 12 else 3 if n < 25 else 4
            col.append({"date": day, "n": n, "level": level, "future": day > today})
        cols.append(col)
    return cols


def today_view(db: Session, learner_id: int, content) -> dict:
    due = spacing.due_topics(db, learner_id)
    cal = activity(db, learner_id)
    days = [c for col in cal for c in col if not c["future"]]
    active_days = sum(1 for c in days if c["n"])
    run = 0                                           # consecutive active days up to today (today may be pending)
    for i, c in enumerate(reversed(days)):
        if c["n"]:
            run += 1
        elif i > 0:
            break
    return {"done": done_today(db, learner_id), "goal": DAILY_GOAL,
            "due": [{"id": t, "title": content.topics[t]["title"]} for t in due if t in content.topics],
            "calendar": cal, "weeks": len(cal), "active_days": active_days, "day_streak": run}


def milestones(db: Session, learner_id: int, gates_passed: int, modules_total: int, course_done: bool) -> list[dict]:
    """Badges earned from what the learner has already done. Read-only; nothing here changes learning or coins."""
    from app.core.models import SpacingReview
    rows = db.execute(select(Attempt.correct, Attempt.hint_taken, func.date(Attempt.created_at))
                      .where(Attempt.learner_id == learner_id, Attempt.context.in_(PRACTICE)).order_by(Attempt.id)).all()
    best = run = 0
    unaided = 0
    per_day: dict[str, int] = {}
    for ok, hint, day in rows:
        run = run + 1 if ok else 0
        best = max(best, run)
        unaided += 1 if ok and not hint else 0
        per_day[str(day)] = per_day.get(str(day), 0) + 1
    reviews = db.scalar(select(func.count(SpacingReview.id)).where(SpacingReview.learner_id == learner_id,
                                                                    SpacingReview.result == "passed")) or 0
    goal_days = sum(1 for n in per_day.values() if n >= DAILY_GOAL)
    correct = sum(1 for ok, _, _ in rows if ok)

    def m(key, icon, title, desc, have, need):
        return {"key": key, "icon": icon, "title": title, "desc": desc, "earned": have >= need,
                "have": min(have, need), "need": need}
    return [
        m("first", "check", "First stitch", "Answer a question correctly", correct, 1),
        m("streak5", "flame", "On a roll", "Five correct in a row", best, 5),
        m("unaided", "target", "On your own", "25 correct answers without help", unaided, 25),
        m("goal", "calendar", "Daily goal", f"Answer {DAILY_GOAL} questions in one day", goal_days, 1),
        m("review", "refresh", "Kept fresh", "Pass three review warm-ups", reviews, 3),
        m("module", "lock", "First patch", "Pass a module checkpoint", gates_passed, 1),
        m("half", "layers", "Halfway", f"Pass {modules_total // 2} module checkpoints", gates_passed, modules_total // 2),
        m("course", "trophy", "Whole quilt", "Finish every module and the final project", 1 if course_done else 0, 1),
    ]
