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


# ---------------------------------------------------------------- background ---

def _q(key: str, text: str, *options: tuple[str, str]) -> dict:
    return {"key": key, "text": text, "options": options}


BACKGROUND = [
    _q("age_band", "Your age", ("18-24", "18 to 24"), ("25-34", "25 to 34"), ("35-44", "35 to 44"), ("45-54", "45 to 54"), ("55+", "55 or over")),
    _q("gender", "Your gender", ("woman", "Woman"), ("man", "Man"), ("another", "Another gender")),
    _q("education", "Highest education completed", ("school", "School"), ("bachelor", "Bachelor's degree"), ("master", "Master's degree"),
       ("doctorate", "Doctorate"), ("other", "Something else")),
    _q("employed", "Are you currently employed?", ("yes", "Yes"), ("no", "No")),
    _q("role", "Which is closest to your work?", ("analysis", "Research or analysis"), ("operations", "Operations or administration"),
       ("finance", "Finance or economics"), ("policy", "Policy or programme work"), ("education", "Education"), ("health", "Health"),
       ("software", "Software development"), ("other", "Something else")),
    _q("years_experience", "Years of work experience", ("0-2", "0 to 2"), ("3-5", "3 to 5"), ("6-10", "6 to 10"), ("11+", "11 or more")),
    _q("prior_programming", "Programming before Quilt", ("none", "None"), ("tutorial", "I've followed a tutorial"),
       ("some", "I've written small programs"), ("regular", "I program regularly")),
    _q("lines_written", "Lines of code you've written, in any language", ("0", "None"), ("1-199", "Fewer than 200"), ("200+", "200 or more")),
    _q("cs_degree", "Do you have a computer science degree?", ("yes", "Yes"), ("no", "No")),
    _q("ai_use_frequency", "How often do you use AI tools?", ("never", "Never"), ("monthly", "A few times a month"),
       ("weekly", "A few times a week"), ("daily", "Most days")),
    _q("hours_per_week", "Hours a week you can give to learning", ("0-2", "Up to 2"), ("3-5", "3 to 5"), ("6+", "6 or more")),
]


def save_background(learner: Learner, form: dict) -> bool:
    """All questions must be answered ("Prefer not to say" counts). Returns False and saves nothing otherwise."""
    answers = {}
    for q in BACKGROUND:
        v = form.get(q["key"])
        if v != "no_answer" and v not in {o[0] for o in q["options"]}:
            return False
        answers[q["key"]] = v
    learner.profile_json = {**(learner.profile_json or {}), **answers}
    return True


def background_done(learner: Learner) -> bool:
    return all(q["key"] in (learner.profile_json or {}) for q in BACKGROUND)


# --------------------------------------------------------------- calibration ---
# Predicted score on the delayed test, asked once before the first question and once after the last.

def prediction(db: Session, learner: Learner, kind: str, moment: str) -> float | None:
    return db.scalar(select(InstrumentResponse.value).where(
        InstrumentResponse.learner_id == learner.id, InstrumentResponse.instrument == "score_prediction",
        InstrumentResponse.wave == kind, InstrumentResponse.item_key == moment).order_by(InstrumentResponse.id).limit(1))


def prediction_due(db: Session, learner: Learner, kind: str) -> str | None:
    if kind != "delayed":
        return None
    s = db.scalars(select(AssessmentSession).where(AssessmentSession.learner_id == learner.id, AssessmentSession.kind == kind)
                   .order_by(AssessmentSession.id.desc()).limit(1)).first()
    if s is not None and s.submitted_at:
        return "after" if prediction(db, learner, kind, "after") is None else None
    if (s is None or s.position == 0) and delayed_available(db, learner) and prediction(db, learner, kind, "before") is None:
        return "before"
    return None


def save_prediction(db: Session, learner: Learner, kind: str, moment: str, value: str) -> bool:
    n = len(items_for(kind, form_for(learner, kind)))
    if prediction_due(db, learner, kind) != moment or not value.isdigit() or int(value) > n:
        return False
    db.add(InstrumentResponse(learner_id=learner.id, instrument="score_prediction", wave=kind, item_key=moment, value=int(value)))
    return True


# ------------------------------------------------------- other AI tools, once a session ---

EXTERNAL_AI_AFTER = 5  # answers into the session


def external_ai_due(db: Session, learner: Learner, session_id: int) -> bool:
    asked = db.scalar(select(InstrumentResponse.id).where(
        InstrumentResponse.learner_id == learner.id, InstrumentResponse.instrument == "external_ai_use",
        InstrumentResponse.item_key == str(session_id)).limit(1))
    n = db.query(Attempt).filter(Attempt.learner_id == learner.id, Attempt.session_id == session_id).count()
    return asked is None and n >= EXTERNAL_AI_AFTER - 1  # the page's own answer is the fifth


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


def wave_done_for(db: Session, learner: Learner, wave: str) -> bool:
    """Has the questionnaire for this wave been answered? (Score predictions share the "delayed" wave label.)"""
    return db.scalar(select(InstrumentResponse.id).where(InstrumentResponse.learner_id == learner.id, InstrumentResponse.wave == wave,
                                                         InstrumentResponse.instrument.in_(list(instruments_for(wave)))).limit(1)) is not None
