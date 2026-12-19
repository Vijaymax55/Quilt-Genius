"""Quilt FastAPI app: routes only. Logic lives in practice.py / fading.py / hints.py."""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from . import fading, hints, practice
from .assess.routes import practice_closed, rater_router, router as assess_router
from .config import settings
from .content import get_content, public_tests, sync_to_db
from .db import SessionLocal, engine, get_db, now
from .events import CLIENT_TYPES, emit
from .markup import md
from .models import (Assessment, Attempt, ChatTurn, Event, ExternalUse, Participant, SelfReport,
                     StudySession)
from .policy import SWITCHES

log = logging.getLogger("quilt")
HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.filters["md"] = md


@asynccontextmanager
async def lifespan(app: FastAPI):
    if inspect(engine).has_table("problems"):
        with SessionLocal() as db:
            sync_to_db(db)
    else:
        log.warning("Database not migrated. Run: make migrate")
    if not settings.arm_map_path.exists():
        log.warning("No arm map at %s: assigned participants cannot practise until it exists.", settings.arm_map_path)
    yield


app = FastAPI(title="Quilt", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="quilt",
                   same_site="strict", https_only=not settings.is_dev, max_age=60 * 60 * 24 * 60)
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
app.include_router(assess_router)
app.include_router(rater_router)


# ------------------------------------------------------------------ helpers ---

def participant(request: Request, db: Session = Depends(get_db)) -> Participant:
    pid = request.session.get("pid")
    p = db.get(Participant, pid) if pid else None
    if p is None or p.withdrawn_at:
        raise HTTPException(401, "login_required")
    return p


def api_guard(request: Request):
    """JSON APIs need a custom header: a cross-site form cannot set it (CSRF guard)."""
    if request.headers.get("x-quilt") != "1":
        raise HTTPException(403, "missing_header")


@app.exception_handler(HTTPException)
async def _http_exc(request: Request, exc: HTTPException):
    if exc.status_code == 401 and not request.url.path.startswith(("/api", "/assess/api")):
        return RedirectResponse("/", 303)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


def render(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, ctx)


def next_step(db: Session, p: Participant) -> str:
    """Where the participant should be: consent -> pre-test -> survey -> practice/journey."""
    from .assess.routes import available_kind
    if p.consented_at is None:
        return "/consent"
    if practice.active_assessment(db, p):
        a = practice.active_assessment(db, p)
        return f"/assess/{a.kind}"
    kind = available_kind(db, p)
    if kind in ("pre", "immediate", "delayed"):
        return f"/assess/{kind}"
    if kind and kind.startswith("survey:"):
        return f"/survey/{kind.split(':')[1]}"
    return "/journey"


# ------------------------------------------------------------------- pages ---

@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db)):
    pid = request.session.get("pid")
    if pid and db.get(Participant, pid):
        return RedirectResponse(next_step(db, db.get(Participant, pid)), 303)
    return render(request, "login.html", note=None)


@app.post("/login")
def login(request: Request, code: str = Form(...), db: Session = Depends(get_db)):
    code = code.strip().upper()
    p = db.scalar(select(Participant).where(Participant.code == code))
    if p is None or p.withdrawn_at:
        return render(request, "login.html", note="That code doesn't match one we have. Check it and try again.")
    request.session.clear()
    request.session["pid"] = p.id
    return RedirectResponse(next_step(db, p), 303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", 303)


@app.get("/consent", response_class=HTMLResponse)
def consent_page(request: Request, p: Participant = Depends(participant)):
    return render(request, "consent.html")


@app.post("/consent")
def consent(request: Request, agree: str = Form(""), p: Participant = Depends(participant), db: Session = Depends(get_db)):
    if agree == "yes" and p.consented_at is None:
        p.consented_at = now()
        emit(db, p.id, "consent", {"version": "1"})
        db.commit()
    return RedirectResponse(next_step(db, p), 303)


@app.get("/journey", response_class=HTMLResponse)
def journey(request: Request, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    from .assess.routes import available_kind
    step = next_step(db, p)
    if step != "/journey":
        return RedirectResponse(step, 303)
    return render(request, "journey.html", j=practice.journey(db, p),
                  ready=practice.rules_of(p) is not None, stage=available_kind(db, p),
                  closed=practice_closed(db, p))


@app.get("/practice", response_class=HTMLResponse)
def practice_page(request: Request, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    step = next_step(db, p)
    if step != "/journey":
        return RedirectResponse(step, 303)
    rules = practice.rules_of(p)
    if rules is None or practice_closed(db, p):
        return RedirectResponse("/journey", 303)
    sess = practice.current_session(db, p)
    concept, row, problem, att, levels = practice.open_problem(db, p, sess)
    practice.touch_session(sess)
    db.commit()
    if concept is None:
        return render(request, "done.html")
    help_ctx = {"channel": rules.channel, "levels": [{"n": lv, **hints.LEVELS[lv]} for lv in levels],
                "docs": concept.get("docs", []),
                "chat": [{"role": t.role, "content": t.content} for t in
                         db.scalars(select(ChatTurn).where(ChatTurn.attempt_id == att.id).order_by(ChatTurn.id))]}
    page = {"problem_id": problem["id"], "tests": public_tests(problem), "session_started": sess.started_at.isoformat() + "Z",
            "session_minutes": settings.session_minutes, "idle_seconds": SWITCHES["idle_salience_seconds"],
            "pyodide": settings.pyodide_url}
    return render(request, "practice.html", concept=concept, problem=problem, code=att.draft_code or problem.get("starter", ""),
                  problem_number=practice.problem_number(db, p, concept["slug"]),
                  meter=fading.meter(practice.to_state(row)), help=help_ctx, page=page,
                  continuity=continuity(db, p, sess, concept))


def continuity(db: Session, p: Participant, sess: StudySession, concept: dict) -> str:
    prev = db.scalar(select(StudySession).where(StudySession.participant_id == p.id, StudySession.ordinal == sess.ordinal - 1))
    if prev is None:
        return f"You're starting with {concept['display_name']}."
    n = db.scalar(select(func.count()).select_from(Event).where(Event.session_id == prev.id, Event.type == "pass")) or 0
    last = f"Last time you solved {n} problem{'s' if n != 1 else ''}." if n else "Last time you got started."
    return f"You're on {concept['display_name']}. {last}"


@app.get("/survey/{wave}", response_class=HTMLResponse)
def survey_page(wave: str, request: Request, p: Participant = Depends(participant)):
    inst = get_content().surveys.get("instruments", {})
    return render(request, "survey.html", wave=wave, instruments={k: v for k, v in inst.items() if wave in v["waves"]})


@app.post("/survey/{wave}")
async def survey_submit(wave: str, request: Request, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    form = await request.form()
    inst = get_content().surveys.get("instruments", {})
    for key, ins in inst.items():
        if wave not in ins["waves"]:
            continue
        for item in ins["items"]:
            v = form.get(f"{key}.{item['key']}")
            if v and v.isdigit():
                db.add(SelfReport(participant_id=p.id, instrument=key, wave=wave, item_key=item["key"], value=int(v)))
    db.add(SelfReport(participant_id=p.id, instrument="_done", wave=wave, item_key="_done", value=1))
    db.commit()
    return RedirectResponse(next_step(db, p), 303)


# --------------------------------------------------------------------- API ---

class ClientEvent(BaseModel):
    type: str
    client_ts: float | None = None
    payload: dict = Field(default_factory=dict)


class EventBatch(BaseModel):
    problem_id: str | None = None
    events: list[ClientEvent] = Field(default_factory=list, max_length=200)


@app.post("/api/events", dependencies=[Depends(api_guard)])
def post_events(batch: EventBatch, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    sess = practice.current_session(db, p)
    accepted = 0
    for e in batch.events:
        if e.type not in CLIENT_TYPES:
            continue  # server-only types (pass, hint_request, ...) can never come from the browser
        payload = e.payload if len(json.dumps(e.payload)) <= 20000 else {"truncated": True}
        emit(db, p.id, e.type, payload, session_id=sess.id, problem_id=batch.problem_id, client_ts=e.client_ts)
        if e.type == "run" and batch.problem_id:
            att = db.scalar(select(Attempt).where(Attempt.participant_id == p.id, Attempt.problem_id == batch.problem_id))
            if att and not att.passed:
                att.run_count += 1
        accepted += 1
    practice.touch_session(sess)
    db.commit()
    return {"accepted": accepted}


class CodeIn(BaseModel):
    code: str = Field(max_length=50_000)


@app.post("/api/autosave", dependencies=[Depends(api_guard)])
def autosave(body: CodeIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    sess = practice.current_session(db, p)
    concept, row = practice.current_concept(db, p, sess)
    if row and row.current_problem_id:
        att = db.scalar(select(Attempt).where(Attempt.participant_id == p.id, Attempt.problem_id == row.current_problem_id))
        if att and not att.passed:
            att.draft_code = body.code
    practice.touch_session(sess)
    db.commit()
    return {"saved": True}


@app.post("/api/submit", dependencies=[Depends(api_guard)])
def submit(body: CodeIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    sess = practice.current_session(db, p)
    out = practice.submit(db, p, sess, body.code)
    practice.touch_session(sess)
    db.commit()
    if out["all_passed"]:
        out["levels"] = []
    else:
        out["levels"] = [{"n": lv, **hints.LEVELS[lv]} for lv in out["levels"]]
    return out


class HintIn(BaseModel):
    level: int
    code: str = Field(default="", max_length=50_000)
    self_explanation: str | None = Field(default=None, max_length=2000)
    dwell_ms: int | None = None


@app.post("/api/hint", dependencies=[Depends(api_guard)])
def hint(body: HintIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    sess = practice.current_session(db, p)
    out = practice.request_hint(db, p, sess, body.level, body.code, body.self_explanation, body.dwell_ms)
    practice.touch_session(sess)
    db.commit()
    return out


@app.post("/api/hint/preview", dependencies=[Depends(api_guard)])
def hint_preview(p: Participant = Depends(participant), db: Session = Depends(get_db)):
    sess = practice.current_session(db, p)
    out = practice.l4_preview(db, p, sess)
    db.commit()
    return out


class ChatIn(BaseModel):
    message: str = Field(max_length=4000)
    code: str = Field(default="", max_length=50_000)


@app.post("/api/chat", dependencies=[Depends(api_guard)])
def chat(body: ChatIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    sess = practice.current_session(db, p)
    out = practice.chat(db, p, sess, body.message, body.code)
    practice.touch_session(sess)
    db.commit()
    return out


@app.get("/api/session/summary", dependencies=[Depends(api_guard)])
def session_summary(p: Participant = Depends(participant), db: Session = Depends(get_db)):
    sess = practice.current_session(db, p)
    out = practice.session_summary(db, p, sess)
    db.commit()
    return out


class ExternalUseIn(BaseModel):
    use: str


@app.post("/api/external-use", dependencies=[Depends(api_guard)])
def external_use(body: ExternalUseIn, p: Participant = Depends(participant), db: Session = Depends(get_db)):
    if body.use not in {"none", "some", "a_lot"}:
        raise HTTPException(422, "bad_value")
    sess = practice.current_session(db, p)
    pastes = db.scalars(select(Event).where(Event.session_id == sess.id, Event.type == "paste")).all()
    large = sum(1 for e in pastes if (e.payload_json or {}).get("size", 0) > 200)
    db.add(ExternalUse(participant_id=p.id, session_id=sess.id, self_reported_use=body.use, large_paste_count=large))
    emit(db, p.id, "external_use", {"use": body.use, "large_pastes": large}, session_id=sess.id)
    db.commit()
    return {"ok": True}
