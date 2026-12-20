"""Protocol scheduling: re-engagement after 7 days inactive, delayed-test invitations, attrition, arm-integrity checks.
Run periodically with `python -m scripts.schedule` (cron in deployment). Email goes through `send_email`.
"""
from __future__ import annotations

import logging
import smtplib
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import now
from app.core.models import (AssistanceEvent, Attempt, CoinLedger, EmailOutbox, Enrolment, Learner, Skip, TierTransition)

log = logging.getLogger("quilt.schedule")
ASSESS_CONTEXTS = ("gate", "comprehension", "pretest", "post_unassisted", "delayed", "capstone_explain", "capstone_repair")


def send_email(db: Session, *, to: str, subject: str, body: str, kind: str, learner_id: int | None = None) -> EmailOutbox:
    row = EmailOutbox(learner_id=learner_id, kind=kind, to_addr=to, subject=subject, body=body)
    db.add(row)
    if settings.email_backend == "smtp" and settings.smtp_host:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings.email_from, to, subject
        msg.set_content(body)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as s:
            s.starttls()
            if settings.smtp_user:
                s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(msg)
    else:
        log.warning("EMAIL (console backend) to=%s subject=%s\n%s", to, subject, body)
    row.sent_at = now()
    return row


def run(db: Session) -> dict:
    sent = {"reengage": 0, "delayed_invite": 0}
    if not settings.study_emails:  # email is used only for sign-in codes; the app shows due tests in-app
        return sent
    base = settings.base_url or f"http://{settings.host}:{settings.port}"
    for l in db.scalars(select(Learner).where(Learner.withdrawn_at.is_(None), Learner.arm.in_(("A", "B")))).all():
        e = db.scalar(select(Enrolment).where(Enrolment.learner_id == l.id))
        if e is None:
            continue
        if (e.programme_ended_at is None and l.last_active_at and now() - l.last_active_at > timedelta(days=settings.inactive_reminder_days)
                and (e.last_reminder_at is None or now() - e.last_reminder_at > timedelta(days=settings.inactive_reminder_days))):
            send_email(db, to=l.email, kind="reengage", learner_id=l.id, subject="Your next question is waiting",
                       body=f"{l.pet_name or 'Your companion'} kept your place. Pick up exactly where you left off: {base}/learn\n"
                            "There's no deadline. If you'd rather stop, you can withdraw any time from Settings.")
            e.last_reminder_at = now()
            sent["reengage"] += 1
        if e.delayed_due_at and now() >= e.delayed_due_at and e.delayed_invited_at is None:
            send_email(db, to=l.email, kind="delayed_invite", learner_id=l.id, subject="Your final check-in is open",
                       body=f"It's been three weeks. One last, short test, on your own: {base}/assess/delayed\n"
                            "It's the most important data point in the study. Thank you.")
            e.delayed_invited_at = now()
            sent["delayed_invite"] += 1
    db.commit()
    return sent


def attrition(db: Session) -> list[dict]:
    out = []
    for l in db.scalars(select(Learner).where(Learner.arm.in_(("A", "B")))).all():
        e = db.scalar(select(Enrolment).where(Enrolment.learner_id == l.id))
        last = db.scalars(select(Attempt).where(Attempt.learner_id == l.id).order_by(Attempt.id.desc()).limit(1)).first()
        tier = db.scalars(select(TierTransition).where(TierTransition.learner_id == l.id).order_by(TierTransition.id.desc()).limit(1)).first()
        week = int((l.last_active_at - e.started_at).days // 7) + 1 if (e and l.last_active_at) else None
        out.append({"pseudo_id": l.pseudo_id, "arm": l.arm, "last_active": l.last_active_at, "active_week": week,
                    "module_at_stop": last.module if last else None, "tier_at_stop": tier.tier_after if tier else None,
                    "finished": bool(e and e.programme_ended_at), "withdrawn": l.withdrawn_at is not None})
    return out


def integrity_violations(db: Session) -> list[str]:
    """Arm A never left tier 3; no assessment item served with assistance; no coin spent on a gate."""
    v = []
    bad = db.scalars(select(TierTransition).join(Learner, Learner.id == TierTransition.learner_id)
                     .where(Learner.arm == "A", TierTransition.tier_after != 3)).all()
    v += [f"Arm A learner {t.learner_id} moved to tier {t.tier_after} on {t.topic}" for t in bad]
    # per learner: forms are counterbalanced, so the same item is assisted for one learner and unassisted for another
    pairs = {(a.learner_id, a.item_id) for a in db.scalars(select(Attempt).where(Attempt.context.in_(ASSESS_CONTEXTS))).all()}
    if pairs:
        items = {i for _, i in pairs}
        for e in db.scalars(select(AssistanceEvent).where(AssistanceEvent.item_id.in_(items))).all():
            if (e.learner_id, e.item_id) in pairs:
                v.append(f"assistance event {e.id} on assessment/gate item {e.item_id}")
        for c in db.scalars(select(CoinLedger).where(CoinLedger.delta < 0, CoinLedger.item_id.in_(items))).all():
            if (c.learner_id, c.item_id) in pairs:
                v.append(f"coins spent on gate/assessment item {c.item_id}")
        for sk in db.scalars(select(Skip).where(Skip.item_id.in_(items))).all():
            if (sk.learner_id, sk.item_id) in pairs:
                v.append(f"skip recorded on gate/assessment item {sk.item_id}")
    gated_ctx = db.scalars(select(Attempt).where(Attempt.context.in_(ASSESS_CONTEXTS), Attempt.tier.is_not(None))).all()
    v += [f"attempt {a.id} in {a.context} recorded with a tier" for a in gated_ctx]
    return v
