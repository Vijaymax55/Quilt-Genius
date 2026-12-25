"""Quilt v2: routes only. Logic lives in learn.py, adaptive.py, policy.py, instruments.py, auth.py."""
from __future__ import annotations

if __name__ == "__main__":  # opened directly (editor Run button): hand over to `make run`, which uses .venv
    import os
    os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    os.execvp("make", ["make", "run"])

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app.learning import adaptive, capstone, economy, learn
from app.accounts import auth
from app.research import instruments
from app.companion import pets
from app.companion.vitals import vitals as pet_vitals
from app.accounts import dashboard
from app.core.config import ROOT, check_startup, settings
from app.core.content import get_content, public_item
from app.core.db import SessionLocal, engine, get_db, now
from app.core.events import CLIENT_TYPES, telemetry
from app.core.markup import md
from app.core.models import AssessmentSession, Attempt, ContentVersion, Draft, GateAttempt, Learner, PasteEvent, Skip
from app.core.strings import S, t

log = logging.getLogger("quilt")
HERE = Path(__file__).parent
UPLOADS = ROOT / "var" / "uploads"
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.filters["md"] = md
templates.env.globals.update(t=t, S=S)


RETIRED_SPECIES = {"muse": "owl"}   # species retired from the registry -> the artwork shown instead (the name is kept)
PET_EXPRESSION_FOR_STATE = {"idle": "happy", "pleased": "happy", "proud": "celebrate", "concerned": "think",
                            "thinking": "think", "resting": "sleep"}


def pet_species(species: str | None) -> str | None:
    """A learner's companion species; retired species map to their replacement, unknown ones to the first species."""
    if not species:
        return None
    species = RETIRED_SPECIES.get(species, species)
    ids = [s["id"] for s in get_content().pets]
    return species if species in ids else ids[0]


def pet_src(species: str | None, expression: str = "happy") -> str:
    sp = pet_species(species) or get_content().pets[0]["id"]
    if expression not in get_content().pet_expressions:
        expression = PET_EXPRESSION_FOR_STATE.get(expression, "happy")
    return f"/static/pets/{sp}/{expression}.webp"


def pet_img(species: str | None, expression: str = "happy", size: int = 96, cls: str = "", alt: str = "", lazy: bool = False):
    """The companion as an <img>: one rendered sprite per expression (see content/pets.yaml)."""
    from markupsafe import Markup, escape
    return Markup('<img class="pet-img {cls}" src="{src}" width="{n}" height="{n}" alt="{alt}" draggable="false"{lz} data-species="{sp}">').format(
        cls=escape(cls), src=pet_src(species, expression), n=size, alt=escape(alt), sp=escape(pet_species(species) or ""),
        lz=Markup(' loading="lazy" decoding="async"') if lazy else Markup(""))


def avatar_url(l: Learner | None) -> str:
    if l is not None and l.avatar == "upload" and l.profile_image:
        return f"/media/avatar?v={l.profile_image[-12:]}"
    return "/static/avatars/default.png"


def display_name(l: Learner | None) -> str:
    if l is None:
        return ""
    return " ".join(x for x in (l.first_name, l.last_name) if x) or l.email.split("@")[0]


templates.env.globals["avatar_url"] = avatar_url


DAILY_GOAL = dashboard.DAILY_GOAL   # practice answers a day; shown as a ring on Learn and Progress


def palette_items(signed_in: bool) -> list[dict]:
    """Entries for the command palette (Ctrl/Cmd+K): pages, every module, and a few actions."""
    c = get_content()
    if signed_in:
        pages = [("Continue learning", "/learn"), ("Learning map", "/map"), ("My pet", "/pet"), ("Profile & progress", "/me"),
                 ("Account settings", "/settings"), ("Curriculum", "/curriculum")]
        mod_href = "/map#{}"
    else:
        pages = [("Start learning", "/signup"), ("Sign in", "/login"), ("How it works", "/journey"), ("Curriculum", "/curriculum"),
                 ("About", "/about")]
        mod_href = "/curriculum"
    items = [{"group": "Go to", "label": label, "href": href} for label, href in pages]
    topics: dict[str, list[str]] = {}
    for tp in c.topics.values():
        topics.setdefault(tp["module"], []).append(tp["title"])
    items += [{"group": "Modules", "label": f"Module {m['id'][1:]} · {m['title']}", "href": mod_href.format(m["id"]),
               "keys": " ".join(topics.get(m["id"], []))} for m in c.modules]
    items += [{"group": "Actions", "label": "Switch light / dark theme", "action": "theme", "keys": "night day mode eclipse"},
              {"group": "Actions", "label": "Hide or show your companion", "action": "pet", "keys": "pet"},
              {"group": "Actions", "label": "Focus mode", "action": "focus", "keys": "focus quiet distraction zen", "hint": "Ctrl ."},
              {"group": "Help", "label": "Keyboard shortcuts", "action": "shortcuts", "hint": "?"}]
    return items


templates.env.globals["palette_items"] = palette_items
templates.env.globals["display_name"] = display_name
templates.env.globals["pet_img"] = pet_img
templates.env.globals["pet_src"] = pet_src
EXPR_LABELS = {"happy": "Happy", "wave": "Wave", "think": "Think", "study": "Study", "celebrate": "Celebrate", "love": "Love",
               "eat": "Eat", "hungry": "Hungry", "sleep": "Sleep", "sad": "Sad", "cry": "Cry", "sick": "Unwell"}
templates.env.globals["expr_labels"] = EXPR_LABELS
templates.env.globals["expressions"] = list(EXPR_LABELS)
templates.env.globals["contact_email"] = settings.contact_email


STATIC_DIR = Path(__file__).parent / "static"


def asset(path: str) -> str:
    """URL for a static file with a version stamp (its last-modified time), so a browser never shows a stale copy."""
    f = STATIC_DIR / path
    try:
        v = int(f.stat().st_mtime)
    except OSError:
        v = 0
    return f"/static/{path}?v={v}"


templates.env.globals["asset"] = asset


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_startup()
    c = get_content()
    if inspect(engine).has_table("content_versions"):
        with SessionLocal() as db:
            if db.get(ContentVersion, c.hash) is None:
                db.add(ContentVersion(hash=c.hash, summary_json=c.summary()))
                db.commit()
    else:
        log.warning("Database not migrated. Run: make migrate")
    if c.errors:
        log.warning("Content has %d validation problems; run make check-content", len(c.errors))
    log.warning("Quilt is running at http://%s:%s  (LLM: %s)", settings.host, settings.port,
                "stub" if settings.use_stub_llm else (f"local model={settings.local_model}" if settings.llm_provider == "local"
                                                      else f"OpenAI judge={settings.judge_model} chat={settings.chat_model}"))
    import threading

    from app.ai import llm
    def get_ready():
        for name in templates.env.list_templates(["html"]):
            templates.env.get_template(name)          # so the first visitor doesn't wait for pages to be compiled
        llm.warm_up()
    threading.Thread(target=get_ready, daemon=True).start()
    yield


app = FastAPI(title="Quilt", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="quilt", same_site="lax",
                   https_only=not settings.is_dev, max_age=60 * 60 * 24 * 30)
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    # pages may be framed only by Quilt itself (the 3D companion is a same-origin frame)
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/static/") and resp.status_code == 200:
        if "v" in request.query_params:               # the address changes when the file does
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif request.url.path.startswith(("/static/fonts/", "/static/vendor/", "/static/pets/")):
            resp.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
        else:
            resp.headers["Cache-Control"] = "no-cache"   # kept, but checked for changes each time
    return resp


# ------------------------------------------------------------------ helpers ---

def current(request: Request, db: Session) -> Learner | None:
    lid = request.session.get("lid")
    l = db.get(Learner, lid) if lid else None
    return l if l and not l.withdrawn_at else None


def learner_dep(request: Request, db: Session = Depends(get_db)) -> Learner:
    l = current(request, db)
    if l is None:
        raise HTTPException(401, "login_required")
    return l


def api_guard(request: Request):
    if request.headers.get("x-quilt") != "1":  # a cross-site form cannot set a custom header
        raise HTTPException(403, "missing_header")


@app.exception_handler(HTTPException)
async def _http_exc(request: Request, exc: HTTPException):
    if exc.status_code == 401 and not request.url.path.startswith("/api"):
        return RedirectResponse("/login", 303)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


def render(request: Request, name: str, **ctx):
    db = SessionLocal()
    try:
        ctx.setdefault("me", current(request, db))
        ctx.setdefault("content_hash", get_content().hash[:12])
        return templates.TemplateResponse(request, name, ctx)
    finally:
        db.close()


def next_step(db: Session, l: Learner) -> str:
    if l.arm == "C":
        return "/assess/home"
    if l.onboarding_step <= 5:
        return "/welcome"
    if l.onboarding_step == 6:
        return "/background"
    return "/learn"


def in_study(l: Learner) -> bool:
    """Everyone who uses Quilt is included, except anyone who has asked to be left out."""
    return l.research_choice not in ("declined", "left")


def pet_ctx(l: Learner | None) -> dict:
    if not l or not l.pet_species:
        return {}
    sp = pet_species(l.pet_species)
    return {"species": sp, "name": l.pet_name or "", "base": f"/static/pets/{sp}/"}


# ------------------------------------------------------------- public pages ---

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(HERE / "static" / "img" / "brand" / "favicon.ico")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    return render(request, "public/landing.html", species=pets.species(), stats=get_content().summary())


@app.get("/about", response_class=HTMLResponse)
def about(request: Request):
    return render(request, "public/about.html")


@app.get("/journey", response_class=HTMLResponse)
def journey(request: Request):
    return render(request, "public/journey.html")


@app.get("/curriculum", response_class=HTMLResponse)
def curriculum(request: Request):
    c = get_content()
    rows = []
    for m in c.modules:
        topics = [{"id": tp["id"], "title": tp["title"], "n": len(c.practice_items(tp["id"])), "note": c.topics[tp["id"]]["note"]} for tp in m["topics"]]
        rows.append({**m, "topic_rows": topics, "n_items": sum(x["n"] for x in topics)})
    chapters = []
    for ch in c.manifest["chapters"]:
        chapters.append({"id": ch["id"], "title": ch["title"], "modules": [r for r in rows if r["chapter"] == ch["id"]]})
    return render(request, "public/curriculum.html", chapters=chapters, capstone=c.manifest["capstone"],
                  n_modules=len(c.modules), n_topics=len(c.topics), n_questions=sum(r["n_items"] for r in rows),
                  hours=sum(m["hours"] for m in c.modules) + c.manifest["capstone"]["hours"], floor=c.item_floor)


@app.get("/research")
def research(request: Request):
    return RedirectResponse("/", 301)  # research details are not public; signed-in learners see an optional invitation


@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request):
    return render(request, "public/privacy.html")


@app.get("/terms", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "public/terms.html")


# --------------------------------------------------------------------- auth ---

@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    return render(request, "account/signup.html", error=None, email="", first_name="", last_name="")


@app.post("/signup")
def signup(request: Request, email: str = Form(...), password: str = Form(...), first_name: str = Form(""),
           last_name: str = Form(""), db: Session = Depends(get_db)):
    email = auth.normalise_email(email)
    first, last = auth.clean_person_name(first_name), auth.clean_person_name(last_name)
    err = None if first and last else "Please add your first and last name."
    err = err or (None if auth.valid_email(email) else "That doesn't look like an email address.")
    err = err or auth.password_problem(password, email)
    if not err and db.scalar(select(Learner.id).where(Learner.email == email)):
        err = "There's already an account with that email. Sign in instead."
    if err:
        return render(request, "account/signup.html", error=err, email=email, first_name=first_name[:60], last_name=last_name[:60])
    l = auth.create_learner(db, email, password, first, last)
    db.commit()
    request.session.clear()
    request.session["lid"] = l.id
    return RedirectResponse("/welcome", 303)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return render(request, "account/login.html", error=None, note=request.query_params.get("note"))


@app.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...), stay: str = Form("on"),
          db: Session = Depends(get_db)):
    l = auth.authenticate(db, email, password)
    if l is None or l.withdrawn_at:
        return render(request, "account/login.html", error="That email and password don't match an account.", note=None)
    db.commit()
    request.session.clear()
    request.session["lid"] = l.id
    return RedirectResponse(next_step(db, l), 303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", 303)


@app.get("/forgot", response_class=HTMLResponse)
def forgot_page(request: Request):
    return render(request, "account/forgot.html", stage="email", email="", error=None)


@app.post("/forgot")
def forgot(request: Request, email: str = Form(...), db: Session = Depends(get_db)):
    auth.start_reset(db, email)
    db.commit()
    return render(request, "account/forgot.html", stage="code", email=auth.normalise_email(email), error=None)


@app.post("/forgot/verify")
def forgot_verify(request: Request, email: str = Form(...), code: str = Form(...), password: str = Form(...),
                  db: Session = Depends(get_db)):
    err = auth.password_problem(password, email)
    l = None
    if not err:
        l, err = auth.finish_reset(db, email, code, password)
    db.commit()
    if l is None:
        return render(request, "account/forgot.html", stage="code", email=auth.normalise_email(email), error=err)
    return RedirectResponse("/login?note=Password+changed.+Sign+in.", 303)


# --------------------------------------------------------------- onboarding ---
# One step: choose a companion and give it a name (suggested names offered). Then straight into learning.

NAME_IDEAS = {"cat": ["Mochi", "Luna", "Pixel"], "dog": ["Biscuit", "Max", "Scout"], "rabbit": ["Clover", "Hops", "Nimbus"],
              "bot": ["Bolt", "Byte", "Sprocket"], "owl": ["Hoot", "Sage", "Atlas"],
              "panda": ["Bao", "Bamboo", "Mei"]}


def name_ideas() -> dict:
    return {s["id"]: NAME_IDEAS.get(s["id"], ["Sunny", "Pip", "Echo"]) for s in pets.species()}


@app.get("/welcome", response_class=HTMLResponse)
def welcome(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if l.onboarding_step > 5 or l.arm == "C":
        return RedirectResponse(next_step(db, l), 303)
    return render(request, "companion/welcome.html", species=pets.species(), ideas=name_ideas(), error=None,
                  chosen=l.pet_species or pets.species()[0]["id"], typed_name=l.pet_name or "")


@app.post("/welcome")
def welcome_post(request: Request, species: str = Form(""), name: str = Form(""), l: Learner = Depends(learner_dep),
                 db: Session = Depends(get_db)):
    if l.onboarding_step > 5 or l.arm == "C":
        return RedirectResponse(next_step(db, l), 303)
    clean = pets.clean_name(name)
    if not pets.valid_species(species) or not clean:
        return render(request, "companion/welcome.html", species=pets.species(), ideas=name_ideas(), chosen=species if pets.valid_species(species) else pets.species()[0]["id"],
                      typed_name=name[:20], error="Pick a companion." if not pets.valid_species(species) else "Use 1 to 20 letters, and keep it friendly.")
    l.pet_species, l.pet_name = species, clean
    l.onboarding_step = 6
    if not l.entry_module:
        l.entry_module = get_content().module_order[0]
    db.commit()
    return render(request, "companion/meet.html", pet=pet_ctx(l), line=t("pet.meet", clean))


@app.get("/onboarding/{step}")
def onboarding(step: int, request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    return RedirectResponse(next_step(db, l), 303)  # the old six-step onboarding is now the single /welcome step


# --------------------------------------------------------------- your data ---
# Everyone's learning data is kept and analysed (see the privacy page). Closing the account takes a person out of the export.

@app.get("/study")
def study_page():
    return RedirectResponse("/privacy", 301)


@app.post("/study/leave")
def study_leave(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    auth.leave_study(db, l, request.client.host if request.client else "")
    db.commit()
    return RedirectResponse("/settings", 303)


class TrackEvent(BaseModel):
    type: str = Field(max_length=20)
    path: str = Field(default="", max_length=200)
    target: str = Field(default="", max_length=120)
    x: int | None = None
    y: int | None = None
    client_ts: float | None = None


class TrackBatch(BaseModel):
    events: list[TrackEvent] = Field(default_factory=list, max_length=100)


TRACK_TYPES = {"page_view", "click", "page_hide", "scroll_depth"}


@app.post("/api/track", dependencies=[Depends(api_guard)])
def api_track(batch: TrackBatch, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    """Clickstream for every signed-in learner."""
    from app.core.events import telemetry
    n = 0
    for e in batch.events:
        if e.type in TRACK_TYPES:
            telemetry(db, l.id, f"ui_{e.type}", {"path": e.path, "target": e.target, "x": e.x, "y": e.y}, client_ts=e.client_ts)
            n += 1
    db.commit()
    return {"accepted": n}


# ------------------------------------------------------------- learning loop ---

@app.get("/learn", response_class=HTMLResponse)
def learn_page(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if next_step(db, l) != "/learn":
        return RedirectResponse(next_step(db, l), 303)
    sess = learn.current_session(db, l)
    scr = learn.screen(db, l, sess)
    db.commit()
    if scr.kind == "programme_end":
        if not capstone.passed(db, l.id):
            return RedirectResponse("/capstone", 303)
        return RedirectResponse("/assess/home" if in_study(l) else "/me?done=1", 303)
    if scr.kind == "no_content":
        return render(request, "learn/no_content.html", module=scr.module, pet=pet_ctx(l),
                      text=t("module.no_content", l.pet_name, module=scr.module["title"]))
    learn.prepare_help(db, l, sess)
    page = {"item": public_item(scr.item), "context": scr.context, "assist": scr.assistance_enabled,
            "skip": scr.skip_allowed, "skip_cost": settings.skip_cost, "pyodide": settings.pyodide_url,
            "draft": scr.draft, "idle_stop": settings.idle_stop_seconds, "ask_checkin": in_study(l) and instruments.external_ai_due(db, l, sess.id),
            "vitals": pet_vitals(db, l.id)}
    done_today = dashboard.done_today(db, l.id)
    return render(request, "learn/learn.html", scr=scr, page=page, pet=pet_ctx(l), balance=economy.balance(db, l.id),
                  today={"done": done_today, "goal": DAILY_GOAL},
                  prog=learn.progress_view(db, l, scr),
                  lesson=content_note(scr), lesson_open=scr.context == "practice" and not adaptive.topic_progress(db, l.id, scr.item["topic"]).attempts,
                  framing=t("help.framing" if scr.assistance_enabled else "panel.disabled", l.pet_name))


def content_note(scr) -> str:
    """The short lesson for the concept on screen, so nobody has to look it up elsewhere. Checkpoints go without."""
    return "" if scr.context in ("gate", "comprehension") else get_content().topics[scr.item["topic"]]["note"]


class SubmitIn(BaseModel):
    item_id: str
    answer: dict
    telemetry: dict = Field(default_factory=dict)


@app.post("/api/submit", dependencies=[Depends(api_guard)])
def api_submit(body: SubmitIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if len(json.dumps(body.answer)) > 60_000:
        raise HTTPException(413, "too_large")
    sess = learn.current_session(db, l)
    try:
        out = learn.submit(db, l, sess, body.item_id, body.answer, body.telemetry)
    except PermissionError:
        raise HTTPException(409, "stale_item")
    db.commit()
    if out["next"] == "retry":
        learn.prepare_help(db, l, sess, answered=True)
    return out


class ItemIn(BaseModel):
    item_id: str


@app.post("/api/assist", dependencies=[Depends(api_guard)])
def api_assist(body: ItemIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    sess = learn.current_session(db, l)
    try:
        out = learn.assist(db, l, sess, body.item_id, trigger="request")
    except learn.AssistanceDisabled:
        raise HTTPException(403, "assistance_disabled")
    db.commit()  # the event is already flushed; commit before the response leaves
    return out


class AnswerIn(BaseModel):
    item_id: str
    index: int
    answer: str = Field(max_length=2000)


@app.post("/api/question", dependencies=[Depends(api_guard)])
def api_question(body: AnswerIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    sess = learn.current_session(db, l)
    try:
        out = learn.answer_question(db, l, sess, body.item_id, body.index, body.answer)
    except learn.AssistanceDisabled:
        raise HTTPException(403, "assistance_disabled")
    db.commit()
    return out


class ChatIn(BaseModel):
    item_id: str
    message: str = Field(max_length=2000)
    code: str = Field(default="", max_length=50_000)


@app.post("/api/chat", dependencies=[Depends(api_guard)])
def api_chat(body: ChatIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    sess = learn.current_session(db, l)
    try:
        out = learn.chat(db, l, sess, body.item_id, body.message, body.code)
    except learn.AssistanceDisabled:
        raise HTTPException(403, "assistance_disabled")
    db.commit()
    return out


class SkipIn(BaseModel):
    item_id: str
    seconds: float = 0


@app.post("/api/skip", dependencies=[Depends(api_guard)])
def api_skip(body: SkipIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    sess = learn.current_session(db, l)
    try:
        out = learn.skip(db, l, sess, body.item_id, body.seconds)
    except economy.SkipNotAllowed as e:
        raise HTTPException(403, str(e))
    db.commit()
    return out


@app.post("/api/move-on", dependencies=[Depends(api_guard)])
def api_move_on(body: ItemIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    learn.move_on(db, l, learn.current_session(db, l), body.item_id)
    db.commit()
    return {"ok": True}


class DraftIn(BaseModel):
    item_id: str
    code: str = Field(max_length=50_000)


@app.post("/api/autosave", dependencies=[Depends(api_guard)])
def api_autosave(body: DraftIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    d = db.get(Draft, {"learner_id": l.id, "item_id": body.item_id})
    if d is None:
        db.add(Draft(learner_id=l.id, item_id=body.item_id, code=body.code))
    else:
        d.code = body.code
    l.last_active_at = now()
    db.commit()
    return {"saved": True}


class ClientEvent(BaseModel):
    type: str
    client_ts: float | None = None
    payload: dict = Field(default_factory=dict)


class EventBatch(BaseModel):
    item_id: str | None = None
    events: list[ClientEvent] = Field(default_factory=list, max_length=200)


@app.post("/api/events", dependencies=[Depends(api_guard)])
def api_events(batch: EventBatch, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    sess = learn.current_session(db, l)
    n = 0
    for e in batch.events:
        if e.type not in CLIENT_TYPES:
            continue
        payload = e.payload if len(json.dumps(e.payload)) <= 10_000 else {"truncated": True}
        telemetry(db, l.id, e.type, payload, session_id=sess.id, item_id=batch.item_id, client_ts=e.client_ts)
        if e.type == "cognitive_load" and str(payload.get("value", "")).isdigit():
            from app.core.models import InstrumentResponse
            db.add(InstrumentResponse(learner_id=l.id, instrument="cognitive_load", wave="task",
                                      item_key=batch.item_id or "", value=int(payload["value"])))
        if e.type == "external_ai" and in_study(l) and str(payload.get("value")) in ("0", "1", "2"):
            from app.core.models import InstrumentResponse
            db.add(InstrumentResponse(learner_id=l.id, instrument="external_ai_use", wave="session",
                                      item_key=str(sess.id), value=int(payload["value"])))
        if e.type == "idle_start":
            pets.react(db, l, "idle")
        n += 1
    db.commit()
    return {"accepted": n}


class PasteIn(BaseModel):
    item_id: str
    chars: int
    source: str
    text: str = Field(default="", max_length=50_000)


@app.post("/api/paste", dependencies=[Depends(api_guard)])
def api_paste(body: PasteIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    c = get_content()
    it = c.items.get(body.item_id)
    passes = None
    if it and it.get("tests") and body.source == "external" and body.chars >= 20:
        from app.learning.grading import grade
        passes = grade(body.text, it["tests"]).all_passed
    db.add(PasteEvent(learner_id=l.id, item_id=body.item_id, chars=body.chars,
                      source="in_app" if body.source == "in_app" else "external", passes_tests=passes))
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- assessment ---

SURVEY_WAVES = ("baseline", "end", "delayed")
ASSESS_TITLES = {"pretest": "Starting point", "post_assisted": "End-of-programme check (with help)",
                 "post_unassisted": "End-of-programme check (on your own)", "delayed": "Three-week skill check"}


@app.get("/assess/home", response_class=HTMLResponse)
def assess_home(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if l.arm != "C" and not in_study(l):
        return RedirectResponse("/me", 303)  # research check-ins are only for people who joined the study
    todo = []
    if not instruments.done(db, l, "pretest") and (l.arm == "C" or not _has_practised(db, l)):
        todo.append("pretest")  # a starting point only means something before the learning starts
    if l.arm == "C" or (_programme_done(db, l) and capstone.passed(db, l.id)):
        for k in instruments.post_order(l):
            if not instruments.done(db, l, k):
                todo.append(k)
                break
    if instruments.delayed_available(db, l):
        todo.append("delayed")
    cap_todo = l.arm != "C" and _programme_done(db, l) and not capstone.passed(db, l.id)
    end_wave = instruments.done(db, l, "post_assisted") and instruments.done(db, l, "post_unassisted") and not instruments.wave_done(db, l, "end")
    joined = in_study(l)
    background = joined and not instruments.background_done(l)
    baseline = joined and not background and not instruments.wave_done(db, l, "baseline")
    predict_after = instruments.prediction_due(db, l, "delayed") == "after"
    delayed_wave = joined and instruments.done(db, l, "delayed") and not predict_after and not instruments.wave_done_for(db, l, "delayed")
    return render(request, "research/assess_home.html", todo=todo, titles=ASSESS_TITLES, end_wave=end_wave, cap_todo=cap_todo,
                  background=background, baseline=baseline, predict_after=predict_after, delayed_wave=delayed_wave,
                  finished=instruments.done(db, l, "delayed"))


def _has_practised(db: Session, l: Learner) -> bool:
    return db.scalar(select(Attempt.id).where(Attempt.learner_id == l.id, Attempt.assessment_id.is_(None)).limit(1)) is not None


def _programme_done(db: Session, l: Learner) -> bool:
    return adaptive.programme_done(db, l, get_content())


@app.get("/assess/{kind}", response_class=HTMLResponse)
def assess_page(kind: str, request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if kind not in instruments.KINDS:
        raise HTTPException(404)
    if l.arm != "C" and not in_study(l):
        return RedirectResponse("/me", 303)
    moment = instruments.prediction_due(db, l, kind)
    if moment:
        return render(request, "research/predict.html", kind=kind, moment=moment, title=ASSESS_TITLES[kind],
                      n=len(instruments.items_for(kind, instruments.form_for(l, kind))))
    if kind == "delayed" and not instruments.delayed_available(db, l):
        return RedirectResponse("/assess/home", 303)
    s = instruments.open_session(db, l, kind)
    db.commit()
    it = instruments.current_item(s)
    if it is None:
        if kind == "pretest" and l.onboarding_step == 4:
            auth.randomise(db, l)
            l.onboarding_step = 5
            db.commit()
            return RedirectResponse(next_step(db, l), 303)
        return RedirectResponse("/learn" if kind == "pretest" and l.arm != "C" else "/assess/home", 303)
    n = len(instruments.items_for(s.kind, s.form))
    assisted = kind == "post_assisted"
    page = {"item": public_item(it), "kind": kind, "assist": assisted, "pyodide": settings.pyodide_url,
            "draft": it.get("starter", ""), "skip": False, "idle_stop": settings.idle_stop_seconds}
    return render(request, "research/assess.html", item=it, page=page, kind=kind, title=ASSESS_TITLES[kind], pos=s.position + 1,
                  n=n, pet=pet_ctx(l), step=4 if kind == "pretest" and l.onboarding_step == 4 else None,
                  pretest_note=kind == "pretest")


@app.post("/assess/{kind}/predict")
def assess_predict(kind: str, moment: str = Form(""), value: str = Form(""), l: Learner = Depends(learner_dep),
                   db: Session = Depends(get_db)):
    if kind not in instruments.KINDS:
        raise HTTPException(404)
    if l.arm != "C" and not in_study(l):
        return RedirectResponse("/me", 303)
    instruments.save_prediction(db, l, kind, moment, value)
    db.commit()
    return RedirectResponse("/assess/home" if moment == "after" else f"/assess/{kind}", 303)


@app.get("/background", response_class=HTMLResponse)
def background_page(request: Request, l: Learner = Depends(learner_dep)):
    if not in_study(l):
        return RedirectResponse("/me", 303)
    return render(request, "research/background.html", questions=instruments.BACKGROUND, answers=l.profile_json or {}, error=None,
                  starting=l.onboarding_step == 6)


@app.post("/background")
async def background_post(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if not in_study(l):
        return RedirectResponse("/me", 303)
    form = dict(await request.form())
    if not instruments.save_background(l, form):
        return render(request, "research/background.html", questions=instruments.BACKGROUND, answers=form,
                      error="Please choose an answer for each question.", starting=l.onboarding_step == 6)
    l.stratum = l.stratum or auth.stratum_of(l.profile_json)
    if l.onboarding_step == 6:
        l.onboarding_step = 7
        db.commit()
        return RedirectResponse("/start", 303)
    db.commit()
    return RedirectResponse("/assess/home", 303)


@app.get("/start", response_class=HTMLResponse)
def start_page(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if l.onboarding_step != 7 or l.arm == "C" or _has_practised(db, l) or instruments.done(db, l, "pretest"):
        return RedirectResponse(next_step(db, l), 303)
    return render(request, "companion/start.html", pet=pet_ctx(l), n=len(instruments.items_for("pretest", "A")))


class AssessIn(BaseModel):
    kind: str
    item_id: str
    answer: dict
    telemetry: dict = Field(default_factory=dict)


@app.post("/api/assess/answer", dependencies=[Depends(api_guard)])
def api_assess_answer(body: AssessIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if body.kind not in instruments.KINDS:
        raise HTTPException(404)
    s = instruments.open_session(db, l, body.kind)
    try:
        out = instruments.answer(db, l, s, body.item_id, body.answer, body.telemetry)
    except PermissionError:
        raise HTTPException(409, "stale_item")
    db.commit()
    return out


class AssessChatIn(BaseModel):
    item_id: str
    message: str = Field(max_length=2000)
    code: str = Field(default="", max_length=50_000)


@app.post("/api/assess/chat", dependencies=[Depends(api_guard)])
def api_assess_chat(body: AssessChatIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    """Only the assisted post-test has a helper. Every other assessment is refused at the route."""
    s = instruments.open_session(db, l, "post_assisted")
    it = instruments.current_item(s)
    if it is None or it["id"] != body.item_id:
        raise HTTPException(403, "assistance_disabled")
    from app.ai import llm
    from app.core.events import log_assistance
    out = llm.chat(db, l, it, 2, body.message, [], "Your companion", "Try reading the code once more, line by line.")
    from app.learning.fading import leaks
    if leaks(it, out["text"]):
        out = {**out, "text": "Try reading the code once more, line by line.", "source": "fallback"}
    log_assistance(db, l, session_id=None, module=it["module"], topic=it["topic"], item_id=it["id"], attempt_no=1,
                   tier_before=3, tier_after=3, trigger="request", kind="llm_chat", source=out["source"],
                   text=out["text"], learner_text=body.message)
    db.commit()
    return {"text": out["text"]}


@app.get("/survey/{wave}", response_class=HTMLResponse)
def survey_page(wave: str, request: Request, l: Learner = Depends(learner_dep)):
    if wave not in SURVEY_WAVES:
        raise HTTPException(404)
    if l.arm != "C" and not in_study(l):
        return RedirectResponse("/me", 303)
    return render(request, "research/survey.html", wave=wave, instruments=instruments.instruments_for(wave))


@app.post("/survey/{wave}")
async def survey_post(wave: str, request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if wave not in SURVEY_WAVES:
        raise HTTPException(404)
    if l.arm != "C" and not in_study(l):
        return RedirectResponse("/me", 303)
    if not instruments.wave_done_for(db, l, wave):  # answers are kept once; a second submit changes nothing
        instruments.save_responses(db, l, wave, dict(await request.form()))
    db.commit()
    return RedirectResponse("/assess/home", 303)


# ------------------------------------------------------------ progress pages ---

def _module_views(db: Session, l: Learner) -> list[dict]:
    """Read-only progress per module and topic, for the Map and the Progress quilt (no policy or help state)."""
    c = get_content()
    cur = adaptive.current_module(db, l, c)
    tried = dict(db.execute(select(Attempt.topic, func.count()).where(Attempt.learner_id == l.id, Attempt.assessment_id.is_(None))
                            .group_by(Attempt.topic)).all())
    mods = []
    for m in c.modules:
        st = adaptive.module_status(db, l, c, m["id"]) if c.has_content(m["id"]) else None
        topics = []
        for tp in m["topics"]:
            # how much help a topic currently gets is not shown here: the map shows progress only
            topics.append({"title": tp["title"], "mastery": adaptive.effective_mastery(db, l.id, tp["id"]),
                           "advanced": bool(st and st["progress"][tp["id"]].advanced), "attempts": tried.get(tp["id"], 0)})
        mods.append({**m, "status": st, "topics_view": topics, "current": m["id"] == cur,
                     "passed": adaptive.gate_passed(db, l.id, m["id"]), "has_content": c.has_content(m["id"])})
    for m in mods:   # how much of the patch is stitched: the average mastery of its topics (0..100)
        tv = m["topics_view"]
        # an untried topic is an empty patch (the mastery estimate starts from a prior, not from evidence)
        m["fill"] = 100 if m["passed"] else round(100 * sum(t["mastery"] for t in tv if t["attempts"]) / len(tv)) if tv else 0
    return mods


@app.get("/map", response_class=HTMLResponse)
def map_page(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    return render(request, "learn/map.html", modules=_module_views(db, l), pet=pet_ctx(l))


@app.get("/me", response_class=HTMLResponse)
def me_page(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    c = get_content()
    atts = db.scalars(select(Attempt).where(Attempt.learner_id == l.id, Attempt.assessment_id.is_(None))).all()
    skips = db.query(Skip).filter(Skip.learner_id == l.id).count()
    per_topic = {}
    for a in atts:
        per_topic.setdefault(a.topic, 0)
        per_topic[a.topic] += 1
    eligible = [tp for tp, n in per_topic.items() if n >= 3 and tp in c.topics]
    ranked = sorted(eligible, key=lambda tp: adaptive.mastery(db, l.id, tp))
    gates = db.scalars(select(GateAttempt).where(GateAttempt.learner_id == l.id, GateAttempt.gate_kind == "module",
                                                 GateAttempt.passed.is_(True)).order_by(GateAttempt.id)).all()
    weeks = sorted({a.created_at.isocalendar()[:2] for a in atts})
    streak = 0
    if weeks:
        import datetime as _dt
        cur = _dt.date.today().isocalendar()[:2]
        wk = set(weeks)
        y, w = cur
        if (y, w) not in wk:
            d = _dt.date.fromisocalendar(y, w, 1) - _dt.timedelta(days=7)
            y, w = d.isocalendar()[:2]
        while (y, w) in wk:
            streak += 1
            d = _dt.date.fromisocalendar(y, w, 1) - _dt.timedelta(days=7)
            y, w = d.isocalendar()[:2]
    progress = []
    for m in c.modules:
        if not c.has_content(m["id"]):
            continue
        progress.append({"title": m["title"], "id": m["id"], "passed": adaptive.gate_passed(db, l.id, m["id"]),
                         "count": adaptive.module_practice_count(db, l.id, c, m["id"]), "floor": c.item_floor})
    return render(request, "account/me.html", pet=pet_ctx(l), mood=pets.current_mood(db, l.id), coins=economy.totals(db, l.id),
                  quilt=_module_views(db, l), today=dashboard.today_view(db, l.id, c), vitals=pet_vitals(db, l.id),
                  attempted=len(atts), correct=sum(1 for a in atts if a.correct), skipped=skips,
                  strengths=[c.topics[x]["title"] for x in ranked[::-1][:3]],
                  growth=[c.topics[x]["title"] for x in ranked[:3] if x not in ranked[::-1][:3]],
                  gates=[{"module": c.module_by_id[g.module]["title"] if g.module in c.module_by_id else "Capstone", "date": g.created_at.date()} for g in gates],
                  week_streak=streak, progress=progress, in_study=in_study(l), done=request.query_params.get("done") == "1",
                  programme_done=_programme_done(db, l) and capstone.passed(db, l.id),
                  milestones=dashboard.milestones(db, l.id, len(gates), len(c.modules), _programme_done(db, l) and capstone.passed(db, l.id)))


def _pet_page(request: Request, db: Session, l: Learner, error: str | None = None, note: str | None = None):
    return render(request, "companion/pet.html", pet=pet_ctx(l), mood=pets.current_mood(db, l.id), history=pets.mood_history(db, l.id, 8),
                  species=pets.species(), ideas=name_ideas(), error=error, note=note or request.query_params.get("note"),
                  vitals=pet_vitals(db, l.id))


@app.get("/pet", response_class=HTMLResponse)
def pet_page(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    return _pet_page(request, db, l)


@app.post("/pet/rename")
def pet_rename(request: Request, name: str = Form(...), l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    clean = pets.clean_name(name)
    if not clean:
        return _pet_page(request, db, l, error="Use 1 to 20 letters, and keep it friendly.")
    l.pet_name, l.pet_renamed = clean, True
    db.commit()
    return RedirectResponse("/pet?note=Name+saved.", 303)


@app.post("/pet/species")
def pet_change_species(request: Request, species: str = Form(""), l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if not pets.valid_species(species):
        return _pet_page(request, db, l, error="Pick one of the companions.")
    l.pet_species = species
    db.commit()
    return RedirectResponse("/pet?note=Companion+changed.", 303)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, l: Learner = Depends(learner_dep)):
    return render(request, "account/settings.html", note=request.query_params.get("note"), error=None, in_study=in_study(l))


@app.post("/settings/profile")
def settings_profile(request: Request, first_name: str = Form(""), last_name: str = Form(""), l: Learner = Depends(learner_dep),
                     db: Session = Depends(get_db)):
    first, last = auth.clean_person_name(first_name), auth.clean_person_name(last_name)
    if not (first and last):
        return render(request, "account/settings.html", note=None, error="Please add your first and last name.", in_study=in_study(l))
    l.first_name, l.last_name = first, last
    db.commit()
    return RedirectResponse("/settings?note=Name+updated.", 303)


@app.post("/settings/avatar")
def settings_avatar(request: Request, avatar: str = Form(""), l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    avatar = "default" if avatar in ("m", "f") else avatar   # the old male/female defaults are now one picture
    if avatar not in ("default", "upload") or (avatar == "upload" and not l.profile_image):
        return render(request, "account/settings.html", note=None, error="Choose one of the pictures.", in_study=in_study(l))
    l.avatar = avatar
    db.commit()
    return RedirectResponse("/settings?note=Picture+updated.", 303)


@app.post("/settings/password")
def settings_password(request: Request, current_pw: str = Form(...), new_pw: str = Form(...),
                      l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if auth.authenticate(db, l.email, current_pw) is None:
        return render(request, "account/settings.html", in_study=in_study(l), note=None, error="Your current password didn't match.")
    err = auth.password_problem(new_pw, l.email)
    if err:
        return render(request, "account/settings.html", in_study=in_study(l), note=None, error=err)
    l.password_hash = auth.ph.hash(new_pw)
    db.commit()
    return RedirectResponse("/settings?note=Password+changed.", 303)


@app.post("/settings/email")
def settings_email(request: Request, email: str = Form(...), l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    email = auth.normalise_email(email)
    if not auth.valid_email(email) or db.scalar(select(Learner.id).where(Learner.email == email, Learner.id != l.id)):
        return render(request, "account/settings.html", in_study=in_study(l), note=None, error="That email can't be used.")
    l.email = email
    db.commit()
    return RedirectResponse("/settings?note=Email+updated.", 303)


@app.post("/settings/picture")
async def settings_picture(request: Request, picture: UploadFile, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    data = await picture.read(2_000_001)
    kind = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "jpg" if data[:3] == b"\xff\xd8\xff" else None
    if kind is None or len(data) > 2_000_000:
        return render(request, "account/settings.html", in_study=in_study(l), note=None, error="Use a PNG or JPEG under 2 MB.")
    UPLOADS.mkdir(parents=True, exist_ok=True)
    path = UPLOADS / f"{l.pseudo_id}.{kind}"
    path.write_bytes(data)
    l.profile_image = path.name
    l.avatar = "upload"
    db.commit()
    return RedirectResponse("/settings?note=Picture+updated.", 303)


@app.get("/media/avatar")
def avatar_file(l: Learner = Depends(learner_dep)):
    if not l.profile_image or not (UPLOADS / l.profile_image).exists():
        raise HTTPException(404)
    return FileResponse(UPLOADS / l.profile_image)


@app.get("/settings/export")
def settings_export(l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    return JSONResponse(auth.export_learner(db, l), headers={"content-disposition": "attachment; filename=quilt-my-data.json"})


@app.post("/settings/withdraw")
def settings_withdraw(request: Request, confirm: str = Form(""), l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if confirm != "withdraw":
        return render(request, "account/settings.html", in_study=in_study(l), note=None, error="Type the word withdraw to confirm.")
    auth.record_consent(db, l, request.client.host if request.client else "", action="withdraw")
    db.commit()
    request.session.clear()
    return RedirectResponse("/?withdrawn=1", 303)


# ------------------------------------------------------------------ capstone ---

@app.get("/capstone", response_class=HTMLResponse)
def capstone_page(request: Request, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if l.arm == "C" or not _programme_done(db, l):
        return RedirectResponse("/learn", 303)
    st = capstone.state(db, l)
    if st["stage"] == "done":
        return RedirectResponse("/assess/home" if in_study(l) else "/me?done=1", 303)
    builds = [a for a in db.scalars(select(Attempt).where(Attempt.learner_id == l.id, Attempt.context == "capstone_build")
                                    .order_by(Attempt.id.desc()).limit(1))]
    draft = db.get(Draft, {"learner_id": l.id, "item_id": "capstone.build"})
    code = st.get("mutated") or (draft.code if draft else (builds[0].answer_text if builds else capstone_starter()))
    item = {"id": f"capstone.{st['stage']}", "type": "write_code", "module": "CAP", "topic": "capstone", "prompt": "", "starter": code, "tests": capstone.RUNS_TEST}
    page = {"item": item, "stage": st["stage"], "pyodide": settings.pyodide_url, "draft": code, "idle_stop": settings.idle_stop_seconds,
            "assist": st["stage"] in ("build", "rebuild")}
    return render(request, "learn/capstone.html", st=st, page=page, pet=pet_ctx(l), last=builds[0] if builds else None)


def capstone_starter() -> str:
    return ("# Your project: something small from your own work.\n"
            "# 1. Write at least one function.\n# 2. Add at least two assert lines that check it.\n\n"
            "def my_function(values):\n    ...\n\n\n# assert my_function([...]) == ...\n")


class CapBuildIn(BaseModel):
    title: str = Field(default="", max_length=120)
    code: str = Field(max_length=20_000)


@app.post("/api/capstone/build", dependencies=[Depends(api_guard)])
def api_cap_build(body: CapBuildIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    if not _programme_done(db, l) or capstone.state(db, l)["stage"] not in ("build", "rebuild"):
        raise HTTPException(409, "not_in_build")
    out = capstone.submit_build(db, l, body.title, body.code)
    db.commit()
    return out


class CapTextIn(BaseModel):
    text: str = Field(default="", max_length=4000)
    code: str = Field(default="", max_length=20_000)


@app.post("/api/capstone/explain", dependencies=[Depends(api_guard)])
def api_cap_explain(body: CapTextIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    try:
        out = capstone.submit_explain(db, l, body.text)
    except PermissionError:
        raise HTTPException(409, "not_in_explain")
    db.commit()
    return out


@app.post("/api/capstone/repair", dependencies=[Depends(api_guard)])
def api_cap_repair(body: CapTextIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    try:
        out = capstone.submit_repair(db, l, body.code)
    except PermissionError:
        raise HTTPException(409, "not_in_repair")
    db.commit()
    return out


@app.post("/api/capstone/chat", dependencies=[Depends(api_guard)])
def api_cap_chat(body: AssessChatIn, l: Learner = Depends(learner_dep), db: Session = Depends(get_db)):
    """Assistance only while building. The defence (explain, repair) refuses at the route."""
    if capstone.state(db, l)["stage"] not in ("build", "rebuild"):
        raise HTTPException(403, "assistance_disabled")
    from app.ai import llm
    from app.core.events import log_assistance
    item = {"id": "capstone.build", "prompt": "The learner is building their own small capstone project.", "code": "", "solution": ""}
    out = llm.chat(db, l, {**item, "learner_code": body.code}, 2, body.message, [], l.pet_name or "Your companion",
                   "Break it into one small function first, then write an assert that checks one example by hand.")
    log_assistance(db, l, session_id=None, module="CAP", topic="capstone", item_id="capstone.build", attempt_no=1, tier_before=2,
                   tier_after=2, trigger="request", kind="llm_chat", source=out["source"], text=out["text"], learner_text=body.message)
    db.commit()
    return {"text": out["text"]}
