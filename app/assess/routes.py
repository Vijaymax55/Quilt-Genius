"""Assessment module: pre-test, immediate post-test, delayed post-test, and the blinded rater view.

Shares nothing with practice except the editor component. No-help mode is structural:
these routes and templates contain no hint, chat or documentation path, the run
endpoint returns a bare pass count, and practice's help APIs refuse while a test is open.
"""
from __future__ import annotations

import hashlib
import json
import random
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, FileSystemLoader
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..content import get_content
from ..db import get_db, now
from ..events import CLIENT_TYPES, emit
from ..grading import counts_only, grade
from ..hints import normalise_code
from ..markup import md
from ..models import (Assessment, AssessmentItem, Participant, Rating, SelfReport, StudySession)

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.loader = ChoiceLoader([FileSystemLoader(str(HERE / "templates")),
                                     FileSystemLoader(str(HERE.parent / "templates"))])
templates.env.filters["md"] = md

router = APIRouter(prefix="/assess")
rater_router = APIRouter(prefix="/rate")

KINDS = {"pre": {"items": 8, "minutes": 30}, "immediate": {"items": 8, "minutes": 30}, "delayed": {"items": 10, "minutes": 45}}
FORM_ORDERS = [("F1", "F2", "F3"), ("F2", "F3", "F1"), ("F3", "F1", "F2"),
               ("F1", "F3", "F2"), ("F2", "F1", "F3"), ("F3", "F2", "F1")]


def participant(request: Request, db: Session = Depends(get_db)) -> Participant:
    pid = request.session.get("pid")
    p = db.get(Participant, pid) if pid else None
    if p is None or p.withdrawn_at:
        raise HTTPException(401, "login_required")
    return p


def api_guard(request: Request):
    if request.headers.get("x-quilt") != "1":
        raise HTTPException(403, "missing_header")


def form_for(p: Participant, kind: str) -> str:
    """Counterbalanced: each participant gets a fixed permutation of the three parallel forms."""
    return FORM_ORDERS[p.id % len(FORM_ORDERS)][list(KINDS).index(kind)]


def _get(db: Session, p: Participant, kind: str) -> Assessment | None:
    return db.scalar(select(Assessment).where(Assessment.participant_id == p.id, Assessment.kind == kind))


def _survey_done(db: Session, p: Participant, wave: str) -> bool:
    if not any(wave in i["waves"] for i in get_content().surveys.get("instruments", {}).values()):
        return True
    return db.scalar(select(SelfReport).where(SelfReport.participant_id == p.id, SelfReport.wave == wave,
                                              SelfReport.instrument == "_done")) is not None


def _done(a: Assessment | None) -> bool:
    return a is not None and a.submitted_at is not None and a.postdicted_score is not None


def available_kind(db: Session, p: Participant) -> str | None:
    """The next study step that is due, if any: 'pre', 'survey:pre', 'immediate', 'delayed', 'survey:delayed'."""
    if not _done(_get(db, p, "pre")):
        return "pre"
    if not _survey_done(db, p, "pre"):
        return "survey:pre"
    sessions = db.scalars(select(StudySession).where(StudySession.participant_id == p.id)
                          .order_by(StudySession.ordinal)).all()
    n = settings.practice_sessions
    if len(sessions) >= n:
        last_practice = sessions[n - 1]
        ended = last_practice.ended_at or last_practice.started_at
        stale = len(sessions) > n or now() - ended > timedelta(minutes=settings.session_gap_minutes)
        if stale and not _done(_get(db, p, "immediate")):
            return "immediate"
        if _done(_get(db, p, "immediate")):
            if not _done(_get(db, p, "delayed")):
                return "delayed" if now() >= ended + timedelta(days=settings.delay_days) else "wait"
            if not _survey_done(db, p, "delayed"):
                return "survey:delayed"
            return "finished"
    return None


def practice_closed(db: Session, p: Participant) -> bool:
    return _get(db, p, "immediate") is not None


def _finish(db: Session, a: Assessment) -> None:
    """Grade every item server-side and close the assessment."""
    if a.submitted_at:
        return
    content = get_content()
    total = 0.0
    for it in db.scalars(select(AssessmentItem).where(AssessmentItem.assessment_id == a.id)):
        item = content.items[it.item_id]
        if normalise_code(it.code_text or "") == normalise_code(item.get("starter", "")):
            # Untouched (or "I don't know"): no credit, even if a stub like `pass` happens to satisfy a check.
            it.tests_passed, it.tests_total, it.auto_pass = 0, len(item["tests"]), False
            continue
        g = grade(it.code_text, item["tests"])
        it.tests_passed, it.tests_total, it.auto_pass = g.passed, g.total, g.all_passed
        total += 3.0 * g.passed / max(g.total, 1)
    a.auto_score = round(total, 2)
    a.final_score = a.auto_score
    a.submitted_at = min(now(), a.deadline_at)
    a.flagged = (a.blur_seconds or 0) > settings.blur_flag_seconds
    emit(db, a.participant_id, "assessment_submit", {"kind": a.kind, "form": a.form_id, "auto_score": a.auto_score,
                                                     "blur_seconds": a.blur_seconds, "flagged": a.flagged})


def _expire(db: Session, a: Assessment | None) -> None:
    if a and a.submitted_at is None and now() >= a.deadline_at:
        _finish(db, a)
        db.commit()


@router.get("/{kind}", response_class=HTMLResponse)
def assess_home(kind: str, request: Request, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    if kind not in KINDS:
        raise HTTPException(404)
    a = _get(db, p, kind)
    _expire(db, a)
    due = available_kind(db, p)
    if a is None:
        if due != kind:
            return RedirectResponse("/", 303)
        items = get_content().forms[form_for(p, kind)]["items"][: KINDS[kind]["items"]]
        return templates.TemplateResponse(request, "assess_intro.html",
                                          {"kind": kind, "n_items": len(items), "minutes": KINDS[kind]["minutes"],
                                           "max_score": 3 * len(items)})
    if a.submitted_at is None:
        return RedirectResponse(f"/assess/{kind}/test", 303)
    if a.postdicted_score is None:
        return templates.TemplateResponse(request, "assess_post.html", {"kind": kind, "max_score": a.max_score})
    return RedirectResponse("/", 303)


@router.post("/{kind}/start")
def assess_start(kind: str, predicted: int = Form(...), p: Participant = Depends(participant), db: Session = Depends(get_db)):
    if kind not in KINDS or available_kind(db, p) != kind or _get(db, p, kind):
        return RedirectResponse(f"/assess/{kind}", 303)
    form_id = form_for(p, kind)
    items = get_content().forms[form_id]["items"][: KINDS[kind]["items"]]
    t = now()
    a = Assessment(participant_id=p.id, kind=kind, form_id=form_id, started_at=t,
                   deadline_at=t + timedelta(minutes=KINDS[kind]["minutes"]), max_score=3 * len(items),
                   predicted_score=max(0, min(predicted, 3 * len(items))))
    db.add(a)
    db.flush()
    for i, it in enumerate(items, 1):
        db.add(AssessmentItem(assessment_id=a.id, item_id=it["id"], position=i, code_text=it.get("starter", ""),
                              tests_total=len(it["tests"])))
    emit(db, p.id, "assessment_start", {"kind": kind, "form": form_id})
    emit(db, p.id, "calibration", {"kind": kind, "when": "before", "value": a.predicted_score})
    db.commit()
    return RedirectResponse(f"/assess/{kind}/test", 303)


@router.get("/{kind}/test", response_class=HTMLResponse)
def assess_test(kind: str, request: Request, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    a = _get(db, p, kind)
    _expire(db, a)
    if a is None or a.submitted_at is not None:
        return RedirectResponse(f"/assess/{kind}", 303)
    content = get_content()
    rows = db.scalars(select(AssessmentItem).where(AssessmentItem.assessment_id == a.id).order_by(AssessmentItem.position)).all()
    items = [{"position": r.position, "title": content.items[r.item_id]["title"],
              "prompt": content.items[r.item_id]["prompt"], "code": r.code_text} for r in rows]
    page = {"kind": kind, "deadline": a.deadline_at.isoformat() + "Z", "now": now().isoformat() + "Z"}
    return templates.TemplateResponse(request, "assess_test.html", {"kind": kind, "items": items, "page": page})


class SaveIn(BaseModel):
    position: int
    code: str = Field(max_length=50_000)
    seconds: float = 0


def _open(db: Session, p: Participant) -> Assessment:
    a = db.scalar(select(Assessment).where(Assessment.participant_id == p.id, Assessment.submitted_at.is_(None)))
    _expire(db, a)
    if a is None or a.submitted_at is not None:
        raise HTTPException(409, "no_open_assessment")
    return a


def _item(db: Session, a: Assessment, position: int) -> AssessmentItem:
    it = db.scalar(select(AssessmentItem).where(AssessmentItem.assessment_id == a.id, AssessmentItem.position == position))
    if it is None:
        raise HTTPException(404)
    return it


@router.post("/api/save", dependencies=[Depends(api_guard)])
def assess_save(body: SaveIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    a = _open(db, p)
    it = _item(db, a, body.position)
    it.code_text = body.code
    it.seconds_spent = (it.seconds_spent or 0) + max(0.0, min(body.seconds, 600.0))
    db.commit()
    return {"saved": True}


@router.post("/api/run", dependencies=[Depends(api_guard)])
def assess_run(body: SaveIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    """A plain pass count. No expected values, no exceptions, no line numbers."""
    a = _open(db, p)
    it = _item(db, a, body.position)
    it.code_text = body.code
    g = grade(body.code, get_content().items[it.item_id]["tests"])
    db.commit()
    return counts_only(g)


class TelemetryIn(BaseModel):
    events: list[dict] = Field(default_factory=list, max_length=200)


@router.post("/api/telemetry", dependencies=[Depends(api_guard)])
def assess_telemetry(body: TelemetryIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    a = _open(db, p)
    for e in body.events:
        t = e.get("type")
        if t not in CLIENT_TYPES:
            continue
        payload = {k: v for k, v in (e.get("payload") or {}).items() if isinstance(v, (int, float, str, bool))}
        payload["assessment_id"] = a.id
        emit(db, p.id, t, payload, client_ts=e.get("client_ts"))
        if t == "window_focus" and isinstance(payload.get("blur_ms"), (int, float)):
            a.blur_seconds = (a.blur_seconds or 0) + max(0, payload["blur_ms"]) / 1000
        if t == "paste":
            a.paste_count = (a.paste_count or 0) + 1
    db.commit()
    return {"ok": True}


@router.post("/{kind}/finish")
def assess_finish(kind: str, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    a = _get(db, p, kind)
    if a and a.submitted_at is None:
        _finish(db, a)
        db.commit()
    return RedirectResponse(f"/assess/{kind}", 303)


@router.post("/{kind}/postdict")
def assess_postdict(kind: str, postdicted: int = Form(...), p: Participant = Depends(participant), db: Session = Depends(get_db)):
    a = _get(db, p, kind)
    if a and a.submitted_at and a.postdicted_score is None:
        a.postdicted_score = max(0, min(postdicted, a.max_score))
        emit(db, p.id, "calibration", {"kind": kind, "when": "after", "value": a.postdicted_score})
        db.commit()
    return RedirectResponse("/", 303)


# ---------------------------------------------------------- blinded rater ---

def _double(item_row_id: int) -> bool:
    """A fixed 20% of items are scored by two raters, for the reliability statistic."""
    return int(hashlib.sha256(f"double:{item_row_id}".encode()).hexdigest(), 16) % 5 == 0


def _rater(request: Request) -> str:
    r = request.session.get("rater")
    if not r:
        raise HTTPException(401, "rater_login_required")
    return r


@rater_router.get("/login", response_class=HTMLResponse)
def rater_login_page(request: Request):
    return templates.TemplateResponse(request, "rate_login.html", {"note": None})


@rater_router.post("/login")
def rater_login(request: Request, token: str = Form(...), handle: str = Form(...)):
    if not settings.rater_token or token != settings.rater_token or not handle.strip():
        return templates.TemplateResponse(request, "rate_login.html", {"note": "That token doesn't match."})
    request.session.clear()
    request.session["rater"] = handle.strip()[:40]
    return RedirectResponse("/rate", 303)


@rater_router.get("", response_class=HTMLResponse)
def rate_next(request: Request, db: Session = Depends(get_db)):
    try:
        rater = _rater(request)
    except HTTPException:
        return RedirectResponse("/rate/login", 303)
    submitted = select(Assessment.id).where(Assessment.submitted_at.is_not(None))
    rows = db.scalars(select(AssessmentItem).where(AssessmentItem.assessment_id.in_(submitted))).all()
    ratings: dict[int, list[Rating]] = {}
    for r in db.scalars(select(Rating)):
        ratings.setdefault(r.assessment_item_id, []).append(r)
    queue = [it for it in rows
             if rater not in {r.rater for r in ratings.get(it.id, [])}
             and len(ratings.get(it.id, [])) < (2 if _double(it.id) else 1)]
    if not queue:
        return templates.TemplateResponse(request, "rate.html", {"item": None, "remaining": 0})
    it = random.SystemRandom().choice(queue)  # random order: no batching by person, arm or test
    content_item = get_content().items[it.item_id]
    # De-identified: no participant code, no arm, no test kind, no auto score.
    view = {"row_id": it.id, "title": content_item["title"], "prompt": content_item["prompt"],
            "rubric": content_item["rubric"], "code": it.code_text}
    return templates.TemplateResponse(request, "rate.html", {"item": view, "remaining": len(queue)})


@rater_router.post("")
def rate_submit(request: Request, row_id: int = Form(...), points: float = Form(...), db: Session = Depends(get_db)):
    rater = _rater(request)
    it = db.get(AssessmentItem, row_id)
    if it is None or not 0 <= points <= 3:
        raise HTTPException(422)
    if db.scalar(select(Rating).where(Rating.assessment_item_id == row_id, Rating.rater == rater)):
        return RedirectResponse("/rate", 303)
    db.add(Rating(assessment_item_id=row_id, rater=rater, points=points))
    if it.rubric_points is None:
        it.rubric_points = points
    db.flush()
    a = db.get(Assessment, it.assessment_id)
    pts = [i.rubric_points for i in db.scalars(select(AssessmentItem).where(AssessmentItem.assessment_id == a.id))]
    if all(x is not None for x in pts):
        a.rater_score = round(sum(pts), 2)
        a.final_score = a.rater_score
    db.commit()
    return RedirectResponse("/rate", 303)
