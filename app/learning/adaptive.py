"""The adaptive engine: the single place that decides where a learner starts, which item comes next, when a topic
advances, when a module gates. Same engine for everyone; every decision is logged with its inputs.

What adapts: entry point, item selection, volume, revisiting, pace.
What never adapts: the pool, the order, gate requirements, coin values, pet rules, copy, UI.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.content import Content
from app.core.db import now
from app.core.events import decision
from app.core.models import Attempt, GateAttempt, Learner, MasteryEstimate, Skip

PRACTICE_CONTEXTS = ("practice", "interleave", "warmup")
TARGET_SUCCESS = 0.75
DECAY_DAYS = 30.0


# ------------------------------------------------------------- mastery ---

class EMAEstimator:
    """Exponential moving average, weighted by difficulty. Swappable (no BKT until there is data to fit)."""
    name = "ema_v1"
    prior = 0.3

    def update(self, m: float, correct: bool, difficulty: int) -> float:
        d = max(1, min(3, int(difficulty)))
        alpha = 0.15 + 0.1 * d if correct else 0.15 + 0.1 * (4 - d)  # hard right counts more; easy wrong costs more
        target = 1.0 if correct else 0.0
        return round(m + alpha * (target - m), 4)

    def predict(self, m: float, difficulty: int) -> float:
        return max(0.02, min(0.98, m + 0.35 - 0.2 * (int(difficulty) - 1)))


ESTIMATOR = EMAEstimator()


def mastery(db: Session, learner_id: int, topic: str) -> float:
    row = db.scalars(select(MasteryEstimate).where(MasteryEstimate.learner_id == learner_id, MasteryEstimate.topic == topic)
                     .order_by(MasteryEstimate.id.desc()).limit(1)).first()
    return row.value if row else ESTIMATOR.prior


def effective_mastery(db: Session, learner_id: int, topic: str, at: datetime | None = None) -> float:
    """Mastery decayed by time since last successful retrieval: this drives the spacing queue."""
    m = mastery(db, learner_id, topic)
    last = db.scalar(select(Attempt.created_at).where(Attempt.learner_id == learner_id, Attempt.topic == topic,
                                                      Attempt.correct.is_(True)).order_by(Attempt.id.desc()).limit(1))
    if last is None:
        return m
    days = ((at or now()) - last).total_seconds() / 86400
    return round(m * math.exp(-days / DECAY_DAYS), 4)


def update_mastery(db: Session, learner_id: int, topic: str, correct: bool, difficulty: int, attempt_id: int) -> float:
    v = ESTIMATOR.update(mastery(db, learner_id, topic), correct, difficulty)
    db.add(MasteryEstimate(learner_id=learner_id, topic=topic, value=v, attempt_id=attempt_id, estimator=ESTIMATOR.name))
    return v


def seed_mastery(db: Session, learner_id: int, topic: str, value: float) -> None:
    db.add(MasteryEstimate(learner_id=learner_id, topic=topic, value=value, estimator="pretest_seed"))


# ------------------------------------------------------------ progress ---

@dataclass
class TopicProgress:
    topic: str
    streak: int = 0
    advanced: bool = False
    attempts: int = 0
    correct: int = 0
    seen: dict = field(default_factory=dict)       # item_id -> last attempt index
    failed: set = field(default_factory=set)


def topic_progress(db: Session, learner_id: int, topic: str) -> TopicProgress:
    """Three consecutive correct practice answers advance the topic; a wrong answer resets the streak."""
    tp = TopicProgress(topic)
    rows = db.scalars(select(Attempt).where(Attempt.learner_id == learner_id, Attempt.topic == topic,
                                            Attempt.context.in_(("practice", "interleave"))).order_by(Attempt.id)).all()
    for i, a in enumerate(rows):
        tp.attempts += 1
        tp.seen[a.item_id] = i
        if a.correct:
            tp.correct += 1
            tp.streak += 1
            tp.failed.discard(a.item_id)
            if tp.streak >= settings.advance_streak or (tp.correct >= 2 * settings.advance_streak and tp.attempts >= 8):
                tp.advanced = True  # three in a row, or steady success over many tries (so nobody loops forever)
        else:
            tp.streak = 0
            tp.failed.add(a.item_id)
    return tp


def module_practice_count(db: Session, learner_id: int, content: Content, module: str) -> int:
    """Items attempted in the module's practice pool (attempts on distinct items + skips) toward the floor."""
    items = {a for (a,) in db.execute(select(Attempt.item_id).where(Attempt.learner_id == learner_id, Attempt.module == module,
                                                                    Attempt.context.in_(("practice", "interleave")))).all()}
    skips = {s for (s,) in db.execute(select(Skip.item_id).where(Skip.learner_id == learner_id, Skip.module == module)).all()}
    n_attempts = db.query(Attempt).filter(Attempt.learner_id == learner_id, Attempt.module == module,
                                          Attempt.context.in_(("practice", "interleave"))).count()
    return max(len(items | skips), n_attempts + len(skips - items))


def gate_passed(db: Session, learner_id: int, module: str) -> bool:
    return db.scalar(select(GateAttempt.id).where(GateAttempt.learner_id == learner_id, GateAttempt.module == module,
                                                  GateAttempt.gate_kind == "module", GateAttempt.passed.is_(True)).limit(1)) is not None


def last_gate_fail(db: Session, learner_id: int, module: str) -> GateAttempt | None:
    g = db.scalars(select(GateAttempt).where(GateAttempt.learner_id == learner_id, GateAttempt.module == module,
                                             GateAttempt.gate_kind == "module").order_by(GateAttempt.id.desc()).limit(1)).first()
    return g if g and not g.passed else None


def current_module(db: Session, learner: Learner, content: Content) -> str:
    start = learner.entry_module or content.module_order[0]
    for mid in content.module_order[content.module_order.index(start):]:
        if not gate_passed(db, learner.id, mid):
            return mid
    return content.module_order[-1]


def programme_done(db: Session, learner: Learner, content: Content) -> bool:
    """Every module from the learner's (pre-test routed) entry module onward has its gate passed. The one definition."""
    order = content.module_order
    start = learner.entry_module if learner.entry_module in order else order[0]
    todo = [m for m in order[order.index(start):] if content.has_content(m)]
    return bool(todo) and all(gate_passed(db, learner.id, m) for m in todo)


def module_status(db: Session, learner: Learner, content: Content, module: str) -> dict:
    m = content.module_by_id[module]
    progress = {t: topic_progress(db, learner.id, t) for t in m["topic_ids"]}
    count = module_practice_count(db, learner.id, content, module)
    all_adv = all(p.advanced for p in progress.values())
    fail = last_gate_fail(db, learner.id, module)
    remediation = None
    if fail is not None:
        since = db.query(Attempt).filter(Attempt.learner_id == learner.id, Attempt.module == module,
                                         Attempt.context.in_(("practice", "interleave")), Attempt.id > fail.attempt_id).count()
        if since < 3:
            weakest = min(m["topic_ids"], key=lambda t: mastery(db, learner.id, t))
            remediation = {"topic": weakest, "remaining": 3 - since}
    ready = (count >= content.item_floor and all_adv and remediation is None and bool(content.gates.get(module)))
    return {"module": module, "progress": progress, "count": count, "floor": content.item_floor,
            "all_advanced": all_adv, "gate_ready": ready, "gate_passed": gate_passed(db, learner.id, module),
            "remediation": remediation}


# ------------------------------------------------------- item selection ---

def current_topic(db: Session, learner: Learner, content: Content, status: dict) -> str:
    if status["remediation"]:
        return status["remediation"]["topic"]
    for t in content.module_by_id[status["module"]]["topic_ids"]:
        if not status["progress"][t].advanced:
            return t
    # all advanced: keep practising the topic with the lowest mastery (pool stays open)
    return min(content.module_by_id[status["module"]]["topic_ids"], key=lambda t: mastery(db, learner.id, t))


def pick_in_topic(db: Session, learner: Learner, content: Content, topic: str, exclude: set | None = None) -> dict | None:
    """Easiest first; then the unseen item whose predicted success is closest to the 70-80% target.
    When the pool is exhausted, recycle: previously failed first, then least recently seen."""
    pool = [i for i in content.practice_items(topic) if i["id"] not in (exclude or set())]
    from app.ai import llm
    if not llm.available():  # items that need a live model to mark are held back, never failed
        pool = [i for i in pool if i["type"] != "write_spec"] or pool
    if not pool:
        return None
    tp = topic_progress(db, learner.id, topic)
    m = mastery(db, learner.id, topic)
    unseen = [i for i in pool if i["id"] not in tp.seen]
    if tp.attempts == 0:
        return min(pool, key=lambda i: (i["difficulty"], i["id"]))
    if unseen:
        return min(unseen, key=lambda i: (abs(ESTIMATOR.predict(m, i["difficulty"]) - TARGET_SUCCESS), i["difficulty"], i["id"]))
    failed = [i for i in pool if i["id"] in tp.failed]
    if failed:
        return min(failed, key=lambda i: tp.seen.get(i["id"], -1))
    return min(pool, key=lambda i: tp.seen.get(i["id"], -1))


def next_practice(db: Session, learner: Learner, content: Content, status: dict, session_practice_n: int) -> tuple[dict | None, str, str]:
    """Returns (item, context, topic). Roughly one in four items interleaves an earlier completed topic."""
    topic = current_topic(db, learner, content, status)
    earlier = [t for mid in content.module_order[:content.module_order.index(status["module"]) + 1]
               for t in content.module_by_id[mid]["topic_ids"]
               if t != topic and content.practice_items(t) and topic_progress(db, learner.id, t).advanced]
    if earlier and session_practice_n % 4 == 3 and not status["remediation"]:
        t2 = min(earlier, key=lambda t: effective_mastery(db, learner.id, t))
        it = pick_in_topic(db, learner, content, t2)
        if it:
            decision(db, learner.id, "next_item", {"topic": topic, "n": session_practice_n, "interleave_from": earlier},
                     {"item": it["id"], "context": "interleave", "topic": t2})
            return it, "interleave", t2
    it = pick_in_topic(db, learner, content, topic)
    if it:
        decision(db, learner.id, "next_item",
                 {"topic": topic, "mastery": mastery(db, learner.id, topic), "n": session_practice_n,
                  "remediation": status["remediation"]},
                 {"item": it["id"], "context": "practice", "difficulty": it["difficulty"]})
    return it, "practice", topic


# --------------------------------------------------------- entry routing ---

def route_entry(db: Session, learner: Learner, content: Content, pretest: list[Attempt]) -> dict:
    """Pre-test -> starting module and per-topic competence. A learner who already knows M0-M1 skips them.
    Routing never goes past the last module that has content."""
    by_topic: dict[str, list[bool]] = {}
    for a in pretest:
        by_topic.setdefault(a.topic, []).append(a.correct)
    competent = {t for t, v in by_topic.items() if v and all(v)}
    entry = content.module_order[0]
    for mid in content.module_order:
        tested = [t for t in content.module_by_id[mid]["topic_ids"] if t in by_topic]
        if tested and all(t in competent for t in tested):
            nxt = content.next_module(mid)
            entry = nxt or mid
            continue
        entry = mid
        break
    routed = entry
    with_content = [m for m in content.module_order if content.has_content(m)]
    if with_content and content.module_order.index(entry) > content.module_order.index(with_content[-1]):
        entry = with_content[-1]
    for t in competent:
        seed_mastery(db, learner.id, t, 0.6)
    learner.entry_module = entry
    out = {"entry_module": entry, "routed_module": routed, "competent_topics": sorted(competent)}
    decision(db, learner.id, "entry_routing", {"pretest": {t: v for t, v in by_topic.items()}}, out)
    return out


def competent_topics(db: Session, learner_id: int) -> set[str]:
    rows = db.scalars(select(MasteryEstimate.topic).where(MasteryEstimate.learner_id == learner_id,
                                                          MasteryEstimate.estimator == "pretest_seed")).all()
    return set(rows)
