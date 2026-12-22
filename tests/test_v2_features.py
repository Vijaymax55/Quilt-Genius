"""OTP password change, email scope, capstone (automated build and defend), ethics-free copy, pets, models."""
import re

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.learning import capstone
from app.research import scheduling
from app.core.config import settings
from app.core.content import get_content
from app.core.db import SessionLocal
from app.main import app
from app.core.models import Attempt, EmailOutbox, GateAttempt, Learner

from conftest import H, PW, ROOT, client_for, make_learner


def _code_from_outbox(email):
    with SessionLocal() as db:
        row = db.scalars(select(EmailOutbox).where(EmailOutbox.to_addr == email).order_by(EmailOutbox.id.desc())).first()
        return re.search(r"\b(\d{6})\b", row.body).group(1)


def test_otp_password_change_and_lockout():
    lid = make_learner("A")
    with SessionLocal() as db:
        email = db.get(Learner, lid).email
    c = TestClient(app)
    r = c.post("/forgot", data={"email": email})
    assert "6-digit code" in r.text
    r = c.post("/forgot", data={"email": "nobody@test.quilt"})
    assert "6-digit code" in r.text  # same response either way
    code = _code_from_outbox(email)
    bad = "000000" if code != "000000" else "111111"
    r = c.post("/forgot/verify", data={"email": email, "code": bad, "password": "a brand new password"})
    assert "Check the email" in r.text
    r = c.post("/forgot/verify", data={"email": email, "code": code, "password": "a brand new password"}, follow_redirects=False)
    assert r.status_code == 303
    assert c.post("/login", data={"email": email, "password": "a brand new password"}, follow_redirects=False).status_code == 303
    r = c.post("/forgot/verify", data={"email": email, "code": code, "password": "another new password"})
    assert "expired" in r.text  # a code works once
    c.post("/forgot", data={"email": email})
    for _ in range(settings.otp_max_attempts):
        c.post("/forgot/verify", data={"email": email, "code": bad, "password": "another new password"})
    real = _code_from_outbox(email)
    r = c.post("/forgot/verify", data={"email": email, "code": real, "password": "another new password"})
    assert "Too many" in r.text


def test_email_only_for_account_codes():
    lid = make_learner("A")
    with SessionLocal() as db:
        assert scheduling.run(db) == {"reengage": 0, "delayed_invite": 0}
        kinds = {k for (k,) in db.execute(select(EmailOutbox.kind)).all()}
        assert kinds <= {"password_reset"}


def test_no_ethics_approval_language_in_app():
    c = TestClient(app)
    lid = make_learner("A")
    lc = client_for(lid)
    pages = [c.get(p).text for p in ("/", "/about", "/journey", "/curriculum", "/privacy", "/terms")]
    pages.append(lc.get("/settings").text)
    for html in pages:
        assert not re.search(r"ethic|governance|human coder", html, re.I)


def _finish_all_modules(lid):
    c = get_content()
    with SessionLocal() as db:
        for m in c.module_order:
            a = Attempt(learner_id=lid, module=m, topic=c.module_by_id[m]["topic_ids"][0], item_id=f"{m}.sim", item_type="x",
                        context="gate", attempt_no=1, tier=None, correct=True, score=1, answer_text="", content_version=c.hash)
            db.add(a)
            db.flush()
            db.add(GateAttempt(learner_id=lid, module=m, gate_kind="module", item_id=f"{m}.sim", attempt_id=a.id, passed=True))
        db.commit()


PROJECT = '''def total_over(amounts, limit):
    total = 0
    for a in amounts:
        if a > limit:
            total = total + a
    return total

assert total_over([50, 150, 200], 100) == 350
assert total_over([100, 101], 100) == 101
'''


def test_capstone_build_and_automated_defence():
    lid = make_learner("B")
    c = client_for(lid)
    assert c.get("/capstone", follow_redirects=False).headers["location"] == "/learn"  # not before the modules
    _finish_all_modules(lid)
    assert c.get("/learn", follow_redirects=False).headers["location"] == "/capstone"
    assert "Build something small" in c.get("/capstone").text
    r = c.post("/api/capstone/build", headers=H, json={"title": "t", "code": "x = 1\n"}).json()
    assert not r["ok"] and any("function" in p for p in r["problems"])
    r = c.post("/api/capstone/build", headers=H, json={"title": "t", "code": PROJECT.replace("== 350", "== 351")}).json()
    assert not r["ok"] and "assert" in " ".join(r["problems"]).lower()
    assert c.post("/api/capstone/chat", headers=H, json={"item_id": "capstone.build", "message": "how do I start?"}).status_code == 200
    r = c.post("/api/capstone/build", headers=H, json={"title": "Sum large claims", "code": PROJECT}).json()
    assert r["ok"]
    page = c.get("/capstone").text
    assert "explain your function" in page and "total_over" in page
    assert c.post("/api/capstone/chat", headers=H, json={"item_id": "capstone.build", "message": "explain it for me"}).status_code == 403
    assert not c.post("/api/capstone/explain", headers=H, json={"text": "it is code"}).json()["ok"]
    r = c.post("/api/capstone/explain", headers=H, json={"text": "total_over returns the total of the amounts above the limit: "
               "it loops over each amount a, so if a is over limit it adds a to total, and returns total"}).json()
    assert r["ok"], r
    page = c.get("/capstone").text
    assert "repair your code" in page
    with SessionLocal() as db:
        st = capstone.state(db, db.get(Learner, lid))
    assert st["stage"] == "repair" and st["mutated"] != PROJECT
    assert not c.post("/api/capstone/repair", headers=H, json={"code": st["mutated"]}).json()["ok"]
    assert c.post("/api/capstone/repair", headers=H, json={"code": PROJECT}).json()["ok"]
    assert c.get("/capstone", follow_redirects=False).headers["location"] == "/assess/home"
    assert "/assess/post_" in c.get("/assess/home").text
    for page in ("/me", "/map", "/pet", "/settings", "/settings/export"):
        assert c.get(page).status_code == 200, page
    assert "Capstone" in c.get("/me").text
    with SessionLocal() as db:
        from app.research.scheduling import integrity_violations
        assert not integrity_violations(db)


def test_pet_registry_is_the_six_companions_with_every_expression():
    c = get_content()
    assert [p["id"] for p in c.pets] == ["cat", "dog", "rabbit", "bot", "owl", "panda"]
    assert len(c.pet_expressions) == 12
    for p in c.pets:
        for e in c.pet_expressions:
            f = ROOT / "app" / "static" / "pets" / p["id"] / f"{e}.webp"
            assert f.exists() and f.stat().st_size < 40_000, f      # small enough for slow connections


def test_retired_species_falls_back_and_keeps_name():
    from app.main import pet_img, pet_species, pet_src
    assert pet_species("fox") == "cat" and pet_species("muse") == "owl" and pet_species(None) is None
    assert pet_src("muse", "proud") == "/static/pets/owl/celebrate.webp"     # old mood names map to expressions
    assert 'src="/static/pets/cat/happy.webp"' in pet_img("axolotl")
    lid = make_learner("B", species="muse", name="Ember")
    page = client_for(lid).get("/pet").text
    assert "Ember" in page and "/static/pets/owl/" in page and "/static/pets/muse" not in page


def test_models_pinned_to_strongest_available():
    assert settings.judge_model.startswith("gpt-5.5") and settings.chat_model.startswith("gpt-5.5")
    assert re.search(r"\d{4}-\d{2}-\d{2}$", settings.judge_model)  # a dated snapshot, never a moving alias


def test_write_spec_never_failed_when_model_unavailable():
    from app.learning import learn
    from app.core.models import Attempt as A
    lid = make_learner("A", entry="M9")
    with SessionLocal() as db:
        l = db.get(Learner, lid)
        sess = learn.current_session(db, l)
        spec_items = [i for i in get_content().practice_items("m9_spec") if i["type"] == "write_spec"]
        assert spec_items
        from app.learning import adaptive
        picked = adaptive.pick_in_topic(db, l, get_content(), "m9_spec")
        assert picked["type"] != "write_spec"  # held back while no model is reachable
        learn._set_current(l, "practice", spec_items[0]["id"])
        out = learn.submit(db, l, sess, spec_items[0]["id"], {"spec": "add two numbers"}, {})
        db.commit()
        assert out["unavailable"] and out["next"] == "next"
        assert db.query(A).filter(A.learner_id == lid, A.item_id == spec_items[0]["id"]).count() == 0


def test_post_tests_schedule_delayed_test_and_rgi():
    from app.research import instruments
    from app.core.models import AssessmentSession, Enrolment, RetentionGap
    from app.core.db import now as _now
    from datetime import timedelta
    lid = make_learner("A")
    with SessionLocal() as db:
        l = db.get(Learner, lid)
        for kind in ("post_assisted", "post_unassisted"):
            s = instruments.open_session(db, l, kind)
            for it in instruments.items_for(kind, s.form):
                instruments.answer(db, l, s, it["id"], {"text": "?"}, {})
        db.commit()
        e = db.scalar(select(Enrolment).where(Enrolment.learner_id == lid))
        assert e.programme_ended_at and 20 <= (e.delayed_due_at - e.programme_ended_at).days <= 21
        assert not instruments.delayed_available(db, l)
        e.delayed_due_at = _now() - timedelta(seconds=1)
        db.commit()
        assert instruments.delayed_available(db, l)
        s = instruments.open_session(db, l, "delayed")
        for it in instruments.items_for("delayed", s.form):
            instruments.answer(db, l, s, it["id"], {"text": "?"}, {})
        db.commit()
        r = db.scalar(select(RetentionGap).where(RetentionGap.learner_id == lid))
        assert r is not None and r.rgi == round(r.p_assisted - r.p_unassisted_delayed, 4) and r.p_unassisted_post is not None


def test_balance_after_award_is_current():
    from conftest import answer, serve
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    r = answer(c, it, True)
    assert r["coins"] == 10 and r["balance"] == 10


def test_routed_learner_reaches_capstone_without_loop():
    """A learner placed past M0 by the pre-test finishes at the capstone (no /learn <-> /capstone loop)."""
    lid = make_learner("B", entry="M3")
    c = get_content()
    with SessionLocal() as db:
        for m in c.module_order[c.module_order.index("M3"):]:
            a = Attempt(learner_id=lid, module=m, topic=c.module_by_id[m]["topic_ids"][0], item_id=f"{m}.sim", item_type="x",
                        context="gate", attempt_no=1, tier=None, correct=True, score=1, answer_text="", content_version=c.hash)
            db.add(a)
            db.flush()
            db.add(GateAttempt(learner_id=lid, module=m, gate_kind="module", item_id=f"{m}.sim", attempt_id=a.id, passed=True))
        db.commit()
    cl = client_for(lid)
    assert cl.get("/learn", follow_redirects=False).headers["location"] == "/capstone"
    assert cl.get("/capstone", follow_redirects=False).status_code == 200


def test_integrity_checker_is_per_learner_and_still_catches_leaks():
    from app.core.events import log_assistance
    from app.research.scheduling import integrity_violations
    a, b = make_learner("A"), make_learner("B")
    c = get_content()
    with SessionLocal() as db:
        db.add(Attempt(learner_id=a, module="M0", topic="m0_interp", item_id="post.p.01", item_type="x", context="post_unassisted",
                       attempt_no=1, tier=None, correct=True, score=1, answer_text="", content_version=c.hash))
        db.commit()
        log_assistance(db, db.get(Learner, b), session_id=None, module="M0", topic="m0_interp", item_id="post.p.01", attempt_no=1,
                       tier_before=3, tier_after=3, trigger="request", kind="llm_chat", source="fallback", text="hi")
        db.commit()
        assert not [x for x in integrity_violations(db) if "post.p.01" in x]   # B had it assisted: allowed
        log_assistance(db, db.get(Learner, a), session_id=None, module="M0", topic="m0_interp", item_id="post.p.01", attempt_no=1,
                       tier_before=3, tier_after=3, trigger="request", kind="llm_chat", source="fallback", text="hi")
        db.commit()
        assert [x for x in integrity_violations(db) if "post.p.01" in x]       # A had it unassisted: caught


def test_landing_shows_the_product_and_movable_companions_only_there():
    c = TestClient(app)
    home = c.get("/").text
    assert "hero_preview" not in home and 'id="pv-lane"' in home and 'id="meet-stage"' in home and "landing.js" in home
    assert home.count('data-expr="') == 12                                  # every expression can be shown
    st = get_content().summary()
    assert f"<b data-count>{st['items']}</b>" in home and f"<b data-count>{st['topics']}</b>" in home   # facts strip comes from the content
    for p in ("/about", "/journey", "/curriculum", "/privacy", "/terms", "/login", "/signup", "/forgot"):
        r = c.get(p)
        assert r.status_code == 200, p
        assert "landing.js" not in r.text and 'role="switch"' in r.text, p
    lc = client_for(make_learner("B"))
    for p in ("/learn", "/map", "/me", "/pet", "/settings", "/assess/home"):
        r = lc.get(p)
        assert r.status_code == 200, p
        assert "landing.js" not in r.text, p
    learn = lc.get("/learn").text
    assert "reveal.js" not in learn and 'id="lane-stage"' in learn and 'id="pet-hide"' in learn


def test_design_system_follows_the_brief():
    css = "".join((ROOT / "app/static/css" / f).read_text() for f in ("app.css", "pages.css", "glass.css"))
    for token in ("--bg: #FAF9F6", "--primary: #2E3A9E", "--teal: #0891B2", "--amber: #F59E0B", "--radius-card: 10px", "cubic-bezier(.2,0,0,1)"):
        assert token in css, token
    assert "prefers-reduced-motion" in css and "font-display: swap" in css
    assert not re.search(r"cubic-bezier\([^)]*1\.[1-9]", css)               # no spring / bounce easing
    for f in ("inter-var.woff2", "jetbrains-mono-var.woff2"):
        assert (ROOT / "app/static/fonts" / f).stat().st_size < 60_000     # self-hosted, subset
    layout = (ROOT / "app/templates/layout.html").read_text()
    assert "fonts.googleapis" not in layout and "aria-current" in layout


def test_companion_never_covers_content():
    js = (ROOT / "app/static/js/companion.js").read_text()
    assert "document.body.appendChild" not in js and "stage.appendChild(el)" in js   # lives in its own container
    css = (ROOT / "app/static/css/app.css").read_text()
    assert ".page-learn main { padding-bottom: var(--lane-h); }" in css             # the page reserves the lane


def _attempt(db, lid, correct, when=None, topic="m0_interpreter"):
    a = Attempt(learner_id=lid, module="M0", topic=topic, item_id="t-item", item_type="predict_output", context="practice",
                attempt_no=1, correct=correct, score=1.0 if correct else 0.0, answer_text="x", content_version="test")
    if when is not None:
        a.created_at = when
    db.add(a)


def test_companion_vitals_follow_real_progress():
    from datetime import timedelta
    from app.companion.vitals import vitals
    from app.core.db import now
    from app.core.models import SpacingReview
    fresh = make_learner("B")
    with SessionLocal() as db:
        v = vitals(db, fresh)
        assert v["mood"] == "wave" and v["answered"] == 0 and v["due"] == 0
        streaky = make_learner("B")
        for _ in range(6):
            _attempt(db, streaky, True)
        db.commit()
        v = vitals(db, streaky)
        assert v["mood"] == "celebrate" and v["streak"] == 6 and v["energy"] == 1.0
        hungry = make_learner("B")
        _attempt(db, hungry, True)
        db.add(SpacingReview(learner_id=hungry, topic="m0_interpreter", interval_index=0, due_at=now() - timedelta(days=1), result="scheduled"))
        db.commit()
        v = vitals(db, hungry)
        assert v["mood"] == "hungry" and v["due"] == 1 and v["tummy"] < 1
        away = make_learner("B")
        _attempt(db, away, True, when=now() - timedelta(days=9))
        db.commit()
        v = vitals(db, away)
        assert v["mood"] == "sick" and v["days_away"] >= 9
    lc = client_for(make_learner("B"))
    assert '"vitals"' in lc.get("/learn").text
    assert "How Pip is doing" in lc.get("/pet").text


def test_3d_companion_engine_is_same_origin_and_safe():
    c = TestClient(app)
    host = c.get("/static/pet3d/pet.html")
    assert host.status_code == 200 and "three.bundle.js" in host.text and "engine.js" in host.text
    assert c.get("/static/vendor/three.bundle.js").status_code == 200
    assert c.get("/").headers.get("x-frame-options") == "SAMEORIGIN"           # only Quilt may frame Quilt
    engine = (ROOT / "app/static/pet3d/engine.js").read_text()
    assert "e.origin !== location.origin" in engine and "postMessage(msg, location.origin)" in engine
    assert "hasOwnProperty.call(api, d.action)" in engine                      # only the published actions run
    for gone in ("downloadCode", "chatReply", "QUIZ", "getElementById('speech')", "fetch("):
        assert gone not in engine, gone                                        # the demo's HUD, chat and download are out
    js = (ROOT / "app/static/js/companion.js").read_text()
    assert "e.origin !== location.origin" in js and "/static/pet3d/pet.html?" in js
    for s in ("cat", "dog", "rabbit", "bot", "owl"):                           # thumbnails are renders of the same pets
        for e in get_content().pet_expressions:
            assert (ROOT / "app/static/pets" / s / f"{e}.webp").exists(), (s, e)


def test_eclipse_switch_glass_palette_and_daily_goal():
    c = TestClient(app)
    home = c.get("/").text
    assert 'class="eclipse"' in home and "ec-moon" in home and "glass.css" in home and "ui.js" in home
    assert 'id="palette"' in home and 'id="shortcuts"' in home and 'id="palette-data"' in home
    data = re.search(r'<script id="palette-data" type="application/json">(.*?)</script>', home, re.S).group(1)
    assert all(f"Module {m['id'][1:]}" in data for m in get_content().modules)
    css = (ROOT / "app/static/css/glass.css").read_text()
    assert "backdrop-filter" in css and "view-transition-new(root)" in css and "prefers-reduced-motion" in css
    lc = client_for(make_learner("B"))
    learn = lc.get("/learn").text
    assert 'id="goal"' in learn and 'data-goal="10"' in learn and 'class="eclipse"' in learn
    assert '"href": "/map#M3"' in lc.get("/map").text.replace("&#34;", '"') or "/map#M3" in lc.get("/map").text
    assert 'id="M3"' in lc.get("/map").text


def test_one_companion_component_for_every_page():
    layout = (ROOT / "app/templates/layout.html").read_text()
    assert layout.count("companion.js") == 1                                         # loaded once, by the layout
    for t in ("learn/learn.html", "public/landing.html", "companion/pet.html"):
        assert "companion.js" not in (ROOT / "app/templates" / t).read_text(), t  # no per-page copies
    for t in ("learn/map.html", "account/me.html"):
        assert "perch(" in (ROOT / "app/templates" / t).read_text(), t            # Map and Progress host the pet
    js = (ROOT / "app/static/js/companion.js").read_text()
    assert "quilt-pet-hidden" in js and "IntersectionObserver" in js                # hide choice respected; lazy
    for t in ("research/assess.html",):
        assert "data-companion" not in (ROOT / "app/templates" / t).read_text()   # assessments stay still and silent


def test_quilt_patches_start_empty_and_fill_from_real_answers():
    from app.main import _module_views
    lid = make_learner("B")
    with SessionLocal() as db:
        l = db.get(Learner, lid)
        assert all(m["fill"] == 0 for m in _module_views(db, l))          # nothing answered: every patch is empty
        for _ in range(4):
            _attempt(db, lid, True)
        db.commit()
        m0 = _module_views(db, l)[0]
        assert 0 < m0["fill"] < 100 and all(m["fill"] == 0 for m in _module_views(db, l)[1:])


def test_progress_dashboard_today_activity_and_milestones():
    from app.accounts import dashboard
    lid = make_learner("B")
    with SessionLocal() as db:
        assert dashboard.done_today(db, lid) == 0
        cal = dashboard.activity(db, lid)
        assert len(cal) == dashboard.CALENDAR_WEEKS and all(len(c) == 7 for c in cal)
        assert sum(d["n"] for c in cal for d in c) == 0
        assert not any(m["earned"] for m in dashboard.milestones(db, lid, 0, 10, False))   # nothing earned before any answer
        _attempt(db, lid, True)
        db.commit()
        assert dashboard.done_today(db, lid) == 1
        assert sum(d["n"] for c in dashboard.activity(db, lid) for d in c) == 1
        ms = {m["key"]: m for m in dashboard.milestones(db, lid, 0, 10, False)}
        assert ms["first"]["earned"] and not ms["streak5"]["earned"] and ms["streak5"]["have"] == 1


def test_prepared_nudge_is_instant_and_only_for_generic_requests():
    from app.ai import llm
    from app.core.models import JudgeCache
    assert llm.is_stuck_message("I'm stuck") and llm.is_stuck_message("help!") and llm.is_stuck_message(llm.STUCK_MESSAGE)
    assert not llm.is_stuck_message("why does line 3 join the text instead of adding?")
    with SessionLocal() as db:
        db.merge(JudgeCache(cache_key=llm._prepared_key("m1.var.01", 3), response_json={"text": "Look at what line 2 copies."},
                            model="test"))
        db.commit()
        out = llm.chat(db, None, {"id": "m1.var.01", "prompt": "p"}, 3, "I'm stuck", [], "Pip", "fallback")
        assert out["text"] == "Look at what line 2 copies." and out.get("prepared")
        assert llm.chat(db, None, {"id": "m1.var.01", "prompt": "p"}, 5, "I'm stuck", [], "Pip", "fallback")["text"] == "fallback"


def test_failed_gate_rotates_to_a_different_variant():
    c = get_content()
    assert all(len(c.gates[m["id"]]) == 3 for m in c.modules)
    assert len({g["id"] for gs in c.gates.values() for g in gs}) == 33
