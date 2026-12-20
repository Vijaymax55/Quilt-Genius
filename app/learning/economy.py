"""Coins. Append-only ledger; the balance is always derived, never stored.

+10 correct practice item, first attempt; +4 correct after a hint; +6 correct spaced warm-up; +25 module complete.
0 on wrong answers (no deductions, ever) and 0 on gates and every assessment.
The only spend: skip a PRACTICE item for 30 coins. Never a gate, comprehension gate, assessment or capstone item.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.models import CoinLedger, Skip

AWARD = {"correct_first": 10, "correct_after_hint": 4, "warmup": 6, "module_complete": 25}
SKIPPABLE_CONTEXTS = {"practice", "interleave"}
NO_COIN_CONTEXTS = {"gate", "comprehension", "pretest", "post_assisted", "post_unassisted", "delayed", "capstone"}


class SkipNotAllowed(PermissionError):
    pass


def balance(db: Session, learner_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(CoinLedger.delta), 0)).where(CoinLedger.learner_id == learner_id)) or 0)


def totals(db: Session, learner_id: int) -> dict:
    earned = db.scalar(select(func.coalesce(func.sum(CoinLedger.delta), 0)).where(CoinLedger.learner_id == learner_id, CoinLedger.delta > 0)) or 0
    spent = -(db.scalar(select(func.coalesce(func.sum(CoinLedger.delta), 0)).where(CoinLedger.learner_id == learner_id, CoinLedger.delta < 0)) or 0)
    return {"earned": int(earned), "spent": int(spent), "held": int(earned - spent)}


def award_for(context: str, correct: bool, first_attempt: bool, hint_taken: bool) -> tuple[int, str] | None:
    if not correct or context in NO_COIN_CONTEXTS:
        return None
    if context == "warmup":
        return AWARD["warmup"], "warmup"
    if hint_taken:
        return AWARD["correct_after_hint"], "correct_after_hint"
    if first_attempt:
        return AWARD["correct_first"], "correct_first"
    return None


def award(db: Session, learner_id: int, amount: int, reason: str, item_id: str | None = None) -> None:
    if amount <= 0:
        raise ValueError("awards are positive; coins never decrease except by a skip")
    db.add(CoinLedger(learner_id=learner_id, delta=amount, reason=reason, item_id=item_id))


def skip(db: Session, learner, *, item: dict, context: str, tier: int | None, seconds: float) -> Skip:
    if context not in SKIPPABLE_CONTEXTS or item.get("comprehension_gate"):
        raise SkipNotAllowed("coins can only skip practice items")
    bal = balance(db, learner.id)
    if bal < settings.skip_cost:
        raise SkipNotAllowed("not enough coins")
    s = Skip(learner_id=learner.id, module=item["module"], topic=item["topic"], item_id=item["id"], tier=tier,
             coin_balance_before=bal, seconds_before_skip=round(seconds, 1))
    db.add(s)
    db.add(CoinLedger(learner_id=learner.id, delta=-settings.skip_cost, reason="skip", item_id=item["id"]))
    db.flush()
    return s
