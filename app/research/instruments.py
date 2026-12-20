"""Assessments (pre-test, post-test assisted/unassisted, delayed transfer test), questionnaires, and the
Retention Gap Index. Assistance is hard-disabled on every assessment except the assisted post-test arm of the
counterbalanced pair. No coins, no skip, pet neutral.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import llm
from app.core.content import get_content
from app.core.db import now
from app.learning.grading import grade_item
from app.core.models import AssessmentSession, Attempt, Enrolment, InstrumentResponse, Learner, RetentionGap

KINDS = {"pretest": ("pretest", "A"), "post_assisted": ("posttest", None), "post_unassisted": ("posttest", None),
         "delayed": ("delayed", "D")}


def post_order(learner: Learner) -> list[str]:
    """Counterbalanced: even ids take assisted first; forms P/Q swap with order."""
    return ["post_assisted", "post_unassisted"] if learner.id % 2 == 0 else ["post_unassisted", "post_assisted"]


def form_for(learner: Learner, kind: str) -> str:
    src, form = KINDS[kind]
    if form:
        return form
    first = post_order(learner)[0]
    return ("P" if kind == first else "Q") if learner.id % 4 < 2 else ("Q" if kind == first else "P")


def items_for(kind: str, form: str) -> list[dict]:
    src = KINDS[kind][0]
    return [get_content().items[i["id"]] for i in get_content().assessments[src]["forms"][form]]


def open_session(db: Session, learner: Learner, kind: str) -> AssessmentSession:
    s = db.scalars(select(AssessmentSession).where(AssessmentSession.learner_id == learner.id, AssessmentSession.kind == kind)
                   .order_by(AssessmentSession.id.desc()).limit(1)).first()
    if s is None:
        s = AssessmentSession(learner_id=learner.id, kind=kind, form=form_for(learner, kind))
        db.add(s)
        db.flush()
    return s


def current_item(s: AssessmentSession) -> dict | None:
    items = items_for(s.kind, s.form)
    return items[s.position] if s.position < len(items) else None


def answer(db: Session, learner: Learner, s: AssessmentSession, item_id: str, ans: dict, tele: dict) -> dict:
    content = get_content()
    it = current_item(s)
    if it is None or it["id"] != item_id or s.submitted_at:
        raise PermissionError("not the current assessment item")
    rubric = content.rubrics.get(it.get("rubric") or "", {})
    res = grade_item(it, ans, judge=lambda i, text, f: llm.judge(db, learner, i, text, f, rubric), rubrics=content.rubrics)
    db.add(Attempt(learner_id=learner.id, assessment_id=s.id, module=it["module"], topic=it["topic"], item_id=it["id"],
                   item_type=it["type"], context=s.kind, attempt_no=1, tier=None, correct=res.correct, score=res.score,
                   hint_taken=False, answer_text=ans.get("code") or ans.get("text") or str(ans), verdict_json=res.verdict,
                   stdout=res.stdout, stderr=res.stderr, runtime_ms=res.runtime_ms, content_version=content.hash,
                   first_keystroke_ms=tele.get("first_keystroke_ms"), edit_count=tele.get("edit_count"),
                   runs_before_submit=tele.get("runs"), active_ms=tele.get("active_ms"), idle_ms=tele.get("idle_ms"),
                   paste_count=tele.get("paste_count")))
    s.position += 1
    if current_item(s) is None:
        finish(db, learner, s)
    db.flush()
    return {"done": s.submitted_at is not None}  # no correctness feedback during assessments


def finish(db: Session, learner: Learner, s: AssessmentSession) -> None:
    rows = db.scalars(select(Attempt).where(Attempt.assessment_id == s.id)).all()
    s.score = round(sum(r.score for r in rows) / max(1, len(rows)), 4)
    s.submitted_at = now()
    db.flush()  # the checks below query submitted_at; the session does not autoflush
    if s.kind == "pretest":
        from app.learning.adaptive import route_entry
        route_entry(db, learner, get_content(), rows)
    if s.kind.startswith("post") and all(done(db, learner, k) for k in ("post_assisted", "post_unassisted")):
        e = db.scalar(select(Enrolment).where(Enrolment.learner_id == learner.id))
        if e is None:
            e = Enrolment(learner_id=learner.id)
            db.add(e)
        e.programme_ended_at = now()
        from app.core.config import settings
        e.delayed_due_at = now() + timedelta(days=settings.delayed_test_days)
    if s.kind == "delayed":
        compute_rgi(db, learner)


def done(db: Session, learner: Learner, kind: str) -> bool:
    return db.scalar(select(AssessmentSession.id).where(AssessmentSession.learner_id == learner.id, AssessmentSession.kind == kind,
                                                        AssessmentSession.submitted_at.is_not(None)).limit(1)) is not None


def score(db: Session, learner: Learner, kind: str) -> float | None:
    return db.scalar(select(AssessmentSession.score).where(AssessmentSession.learner_id == learner.id, AssessmentSession.kind == kind,
                                                           AssessmentSession.submitted_at.is_not(None)).order_by(AssessmentSession.id.desc()).limit(1))


def compute_rgi(db: Session, learner: Learner) -> RetentionGap | None:
    """RGI = P_assisted - P_unassisted_delayed, stored with its components (never only the difference)."""
    pa, pd, pu = score(db, learner, "post_assisted"), score(db, learner, "delayed"), score(db, learner, "post_unassisted")
    if pa is None or pd is None:
        return None
    r = RetentionGap(learner_id=learner.id, p_assisted=pa, p_unassisted_post=pu, p_unassisted_delayed=pd, rgi=round(pa - pd, 4))
    db.add(r)
    return r


def delayed_available(db: Session, learner: Learner) -> bool:
    e = db.scalar(select(Enrolment).where(Enrolment.learner_id == learner.id))
    return bool(e and e.delayed_due_at and now() >= e.delayed_due_at and not done(db, learner, "delayed"))


# ------------------------------------------------------------ questionnaires ---

def instruments_for(wave: str) -> dict:
    return {k: v for k, v in get_content().instruments.items() if wave in v["waves"]}


def save_responses(db: Session, learner: Learner, wave: str, form: dict) -> int:
    n = 0
    for key, ins in instruments_for(wave).items():
        lo, hi = ins["scale"]["min"], ins["scale"]["max"]
        for it in ins["items"]:
            v = form.get(f"{key}.{it['key']}")
            if v is not None and str(v).lstrip("-").isdigit() and lo <= int(v) <= hi:
                db.add(InstrumentResponse(learner_id=learner.id, instrument=key, wave=wave, item_key=it["key"], value=int(v)))
                n += 1
    return n


def wave_done(db: Session, learner: Learner, wave: str) -> bool:
    return db.scalar(select(InstrumentResponse.id).where(InstrumentResponse.learner_id == learner.id,
                                                         InstrumentResponse.wave == wave).limit(1)) is not None
