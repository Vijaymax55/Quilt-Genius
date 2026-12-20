"""Assistance policy: tiers, arms, fading rules. The ONLY between-arm difference in the platform.

Arm A: tier pinned at 3, always.
Arm B: per topic, tier falls one step on a failed decision point and rises one step only on evidenced take-up;
       never above 3 in a topic until that topic's comprehension gate is passed at SOLO relational.
Arm C: no learning account (assessment only).
Every transition is written to tier_transitions with its trigger.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import GateAttempt, Learner, TierTransition

CONSTANT_TIER = 3
MIN_TIER, MAX_TIER = 1, 5
TAKE_UP_EVIDENCE = {"diagnostic_answer", "corrected_trace", "passing_explanation"}


def current_tier(db: Session, learner: Learner, topic: str) -> int | None:
    row = db.scalars(select(TierTransition).where(TierTransition.learner_id == learner.id, TierTransition.topic == topic)
                     .order_by(TierTransition.id.desc()).limit(1)).first()
    return row.tier_after if row else None


def ensure_tier(db: Session, learner: Learner, topic: str, *, module_entry_tier: int, competent: bool) -> int:
    t = current_tier(db, learner, topic)
    if t is not None:
        return t
    if learner.arm == "B":
        t = max(module_entry_tier, 4) if competent else module_entry_tier
        evidence = "pretest_competent" if competent else f"module_entry_tier_{module_entry_tier}"
    else:
        t, evidence = CONSTANT_TIER, "arm_constant"
    db.add(TierTransition(learner_id=learner.id, topic=topic, tier_before=None, tier_after=t,
                          trigger="entry_routing", evidence=evidence))
    db.flush()
    return t


def comprehension_passed(db: Session, learner: Learner, topic: str) -> bool:
    return db.scalar(select(GateAttempt.id).where(GateAttempt.learner_id == learner.id, GateAttempt.topic == topic,
                                                  GateAttempt.gate_kind == "comprehension", GateAttempt.passed.is_(True))
                     .limit(1)) is not None


def _move(db: Session, learner: Learner, topic: str, new: int, trigger: str, evidence: str) -> int:
    old = current_tier(db, learner, topic)
    if old is None or new == old:
        return old if old is not None else new
    db.add(TierTransition(learner_id=learner.id, topic=topic, tier_before=old, tier_after=new,
                          trigger=trigger, evidence=evidence[:120]))
    db.flush()
    return new


def on_failed_decision(db: Session, learner: Learner, topic: str, evidence: str) -> int:
    """Escalate assistance one step (tier down). Arm A never moves."""
    t = current_tier(db, learner, topic)
    if learner.arm != "B" or t is None:
        return t
    return _move(db, learner, topic, max(MIN_TIER, t - 1), "failed_decision", evidence)


def on_take_up(db: Session, learner: Learner, topic: str, evidence: str) -> int:
    """Fade one step (tier up) on evidenced engagement only. Silence, closing the panel or clicking through never call this."""
    t = current_tier(db, learner, topic)
    if learner.arm != "B" or t is None:
        return t
    if evidence.split(":")[0] not in TAKE_UP_EVIDENCE:
        raise ValueError(f"not evidence of take-up: {evidence}")
    ceiling = MAX_TIER if comprehension_passed(db, learner, topic) else CONSTANT_TIER
    new = t + 1 if t + 1 <= ceiling else t  # never fades past the comprehension gate; never forced down either
    return _move(db, learner, topic, new, "take_up", evidence)
