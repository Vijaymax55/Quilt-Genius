"""The adaptive engine: the single place that decides where a learner starts, which question comes next, when a topic
is passed and when a module gates. Every decision is logged with its inputs; none of it is shown to the learner.

Passing a topic
  - 3 questions in a row solved alone (right first time, no help), all at the learner's level for that topic; or
  - 6 questions solved in all, however many mistakes or hints it took, so nobody is stuck for ever.
  Until then the learner gets more questions on the same concept at the same level.
  (3 in a row: Kelly et al. 2015. The way out: "wheel-spinning", Beck & Gong 2013.)

Difficulty
  Each question starts from its author's level (1, 2, 3) and is then corrected by real answers with the Elo method
  (Pelanek 2016): an answer is a match between learner and question. Beating a hard question raises ability most;
  a question many people miss becomes harder. A learner's level in a topic is the one they are predicted to solve
  about three times in four, and it is fixed when the topic starts.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.content import Content
from app.core.accounts import is_test_account
from app.core.db import now
from app.core.events import decision
from app.core.models import Attempt, Decision, DifficultyUpdate, GateAttempt, Learner, MasteryEstimate, Skip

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
    streak: int = 0                                # solved alone, in a row
    solved: int = 0                                # solved at all
    advanced: bool = False
    attempts: int = 0
    correct: int = 0
    seen: dict = field(default_factory=dict)       # item_id -> last attempt index (skipped questions count as seen)
    failed: set = field(default_factory=set)       # not yet solved alone since the last miss


def topic_progress(db: Session, learner_id: int, topic: str) -> TopicProgress:
    """See the module docstring for the rule. A passed topic stays passed."""
    tp = TopicProgress(topic)
    for (iid,) in db.execute(select(Skip.item_id).where(Skip.learner_id == learner_id, Skip.topic == topic)).all():
        tp.seen[iid] = -1
    rows = db.scalars(select(Attempt).where(Attempt.learner_id == learner_id, Attempt.topic == topic,
                                            Attempt.context.in_(("practice", "interleave"))).order_by(Attempt.id)).all()
    prev = None
    for i, a in enumerate(rows):
        tp.attempts += 1
        tp.seen[a.item_id] = i
        retry = prev is not None and prev.item_id == a.item_id and not prev.correct
        if a.correct:
            alone = not a.hint_taken and not retry
            tp.correct += 1
            tp.solved += 1
            tp.streak = tp.streak + 1 if alone else 0
            if alone:
                tp.failed.discard(a.item_id)
            else:
                tp.failed.add(a.item_id)
            if tp.streak >= settings.advance_streak or tp.solved >= settings.advance_solved:
                tp.advanced = True
        else:
            tp.streak = 0
            tp.failed.add(a.item_id)
        prev = a
    return tp


# ---------------------------------------------------------- difficulty ---

START = {1: -1.5, 2: 0.0, 3: 1.5}      # author's level -> starting difficulty (logits)
START_ABILITY = -0.4                   # a newcomer solves a level 1 question about 3 times in 4
TRUST_AFTER = 30                       # answers before a question may change level
MIN_AT_LEVEL = 3                       # a level needs this many questions to be a topic's working level


def expected(ability: float, difficulty: float) -> float:
    return 1 / (1 + math.exp(difficulty - ability))


def ability(db: Session, learner_id: int) -> float:
    v = db.scalar(select(DifficultyUpdate.ability).where(DifficultyUpdate.learner_id == learner_id)
                  .order_by(DifficultyUpdate.id.desc()).limit(1))
    return START_ABILITY if v is None else v


def difficulties(db: Session, items: list[dict]) -> dict[str, tuple[float, int]]:
    """item id -> (difficulty, answers behind it)."""
    ids = [i["id"] for i in items]
    newest = select(func.max(DifficultyUpdate.id)).where(DifficultyUpdate.item_id.in_(ids)).group_by(DifficultyUpdate.item_id)
    known = {u.item_id: (u.difficulty, u.answers_counted) for u in db.scalars(select(DifficultyUpdate).where(DifficultyUpdate.id.in_(newest)))}
    return {i["id"]: known.get(i["id"], (START[max(1, min(3, int(i["difficulty"])))], 0)) for i in items}


def level_of(item: dict, difficulty: float, answers: int) -> int:
    if answers < TRUST_AFTER:
        return max(1, min(3, int(item["difficulty"])))
    return 1 if difficulty < -0.75 else 2 if difficulty < 0.75 else 3


def learn_difficulty(db: Session, learner: Learner, item: dict, attempt_id: int, alone: bool) -> None:
    """One Elo update, on the first answer each time a question is served. Steps shrink as evidence builds up."""
    me = ability(db, learner.id)
    d, n = difficulties(db, [item])[item["id"]]
    mine = db.query(DifficultyUpdate).filter(DifficultyUpdate.learner_id == learner.id).count()
    p = expected(me, d)
    gap = float(alone) - p
    counts = not is_test_account(learner.email)
    db.add(DifficultyUpdate(learner_id=learner.id, item_id=item["id"], attempt_id=attempt_id, solved_alone=alone, expected=round(p, 4),
                            ability=round(max(-4.0, min(4.0, me + max(0.25, 0.8 / (1 + 0.05 * mine)) * gap)), 4),
                            difficulty=round(max(-4.0, min(4.0, d - 1.0 / (1 + 0.05 * n) * gap)), 4) if counts else d,
                            answers_counted=n + counts))


def topic_level(db: Session, learner: Learner, topic: str, items: list[dict], diff: dict) -> int:
    """The learner's level for this topic: chosen once, when the topic starts, then kept."""
    for d in db.scalars(select(Decision).where(Decision.learner_id == learner.id, Decision.kind == "topic_level").order_by(Decision.id.desc())):
        if d.inputs_json.get("topic") == topic:
            return int(d.output_json["level"])
    levels: dict[int, list[float]] = {}
    for i in items:
        levels.setdefault(level_of(i, *diff[i["id"]]), []).append(diff[i["id"]][0])
    usable = {k: v for k, v in levels.items() if len(v) >= MIN_AT_LEVEL} or levels
    me = ability(db, learner.id)
    level = min(usable, key=lambda k: (abs(expected(me, sum(usable[k]) / len(usable[k])) - TARGET_SUCCESS), k))
    decision(db, learner.id, "topic_level", {"topic": topic, "ability": me, "available": {str(k): len(v) for k, v in sorted(levels.items())}},
             {"level": level})
    return level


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
    """The next question on this concept, at the learner's level for it:
    1. one they have not met; 2. one they missed or needed help with (never the one just answered);
    3. an unmet question at the nearest other level; 4. the one met longest ago.
    Among equals, the order differs from learner to learner."""
    pool = [i for i in content.practice_items(topic) if i["id"] not in (exclude or set())]
    from app.ai import llm
    if not llm.available():  # items that need a live model to mark are held back, never failed
        pool = [i for i in pool if i["type"] != "write_spec"] or pool
    if not pool:
        return None
    tp = topic_progress(db, learner.id, topic)
    diff = difficulties(db, pool)
    level = topic_level(db, learner, topic, pool, diff)
    me = ability(db, learner.id)
    at = {i["id"]: level_of(i, *diff[i["id"]]) for i in pool}
    last = max(tp.seen, key=tp.seen.get) if tp.seen else None

    def order(i: dict):
        near = round(abs(expected(me, diff[i["id"]][0]) - TARGET_SUCCESS), 1)
        return near, hashlib.sha256(f"{learner.pseudo_id}|{i['id']}".encode()).hexdigest()
    fresh = [i for i in pool if i["id"] not in tp.seen]
    same = [i for i in fresh if at[i["id"]] == level]
    if same:
        return min(same, key=order)
    again = [i for i in pool if i["id"] in tp.failed and at[i["id"]] == level and i["id"] != last]
    if again:
        return min(again, key=lambda i: tp.seen[i["id"]])
    if fresh:
        return min(fresh, key=lambda i: (abs(at[i["id"]] - level), at[i["id"]], *order(i)))
    return min(pool, key=lambda i: (i["id"] == last, tp.seen.get(i["id"], -1)))


def next_practice(db: Session, learner: Learner, content: Content, status: dict, session_practice_n: int) -> tuple[dict | None, str, str]:
    """Returns (item, context, topic). Roughly one in four questions revisits an earlier passed topic, but never
    while the learner is still working through a miss on the current one."""
    topic = current_topic(db, learner, content, status)
    earlier = [t for mid in content.module_order[:content.module_order.index(status["module"]) + 1]
               for t in content.module_by_id[mid]["topic_ids"]
               if t != topic and content.practice_items(t) and topic_progress(db, learner.id, t).advanced]
    if earlier and session_practice_n % 4 == 3 and not status["remediation"] and not topic_progress(db, learner.id, topic).failed:
        t2 = min(earlier, key=lambda t: effective_mastery(db, learner.id, t))
        it = pick_in_topic(db, learner, content, t2)
        if it:
            decision(db, learner.id, "next_item", {"topic": topic, "n": session_practice_n, "interleave_from": earlier},
                     {"item": it["id"], "context": "interleave", "topic": t2})
            return it, "interleave", t2
    it = pick_in_topic(db, learner, content, topic)
    if it:
        decision(db, learner.id, "next_item",
                 {"topic": topic, "mastery": mastery(db, learner.id, topic), "ability": ability(db, learner.id), "n": session_practice_n,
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
