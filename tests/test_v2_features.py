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


def test_pet_registry_is_the_five_companions_with_assets():
    pets = get_content().pets
    assert [p["id"] for p in pets] == ["cat", "dog", "rabbit", "bot", "muse"]
    for p in pets:
        svg = (ROOT / "app" / "static" / "pets" / f"{p['id']}.svg").read_text()
        for cls in ("p-shadow", "p-body", "p-head", "p-eyes", "p-eyes-closed", "p-mouth-smile", "p-mouth-worry"):
            assert cls in svg, (p["id"], cls)
        assert len(svg) < 20_000


def test_retired_species_falls_back_and_keeps_name():
    from app.main import pet_species, pet_svg
    assert pet_species("fox") == "cat" and pet_species("muse") == "muse" and pet_species(None) is None
    assert "pet-svg" in pet_svg("axolotl")
    lid = make_learner("B", species="fox", name="Ember")
    page = client_for(lid).get("/pet").text
    assert "Ember" in page and "pet-svg" in page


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


def test_hero_animation_landing_only_and_pages_render():
    c = TestClient(app)
    home = c.get("/").text
    assert "hero-anim" in home and "/static/css/hero.css" in home and 'aria-hidden="true"' in home and "hero-anim__alt" in home
    assert home.count('class="roamer"') == 5 and "petplay.js" in home
    for p in ("/about", "/journey", "/curriculum", "/privacy", "/terms", "/login", "/signup", "/forgot"):
        r = c.get(p)
        assert r.status_code == 200, p
        assert "hero-anim" not in r.text and "hero.css" not in r.text, p
        assert 'role="switch"' in r.text, p
    lc = client_for(make_learner("B"))
    for p in ("/learn", "/map", "/me", "/pet", "/settings", "/assess/home"):
        r = lc.get(p)
        assert r.status_code == 200, p
        assert "hero-anim" not in r.text and "hero.css" not in r.text, p
    learn = lc.get("/learn").text
    assert "petplay.js" not in learn and "reveal.js" not in learn  # nothing animates in the app unless it teaches


def test_hero_assets_follow_the_brief():
    css = (ROOT / "app/static/css/hero.css").read_text()
    part = (ROOT / "app/templates/partials/hero_animation.html").read_text()
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", css + part)          # theme variables only
    assert "<script" not in part                                        # no JavaScript
    animated = re.findall(r"@keyframes[^{]+\{(.*?)\}\s*\}", css, re.S)
    props = set(re.findall(r"([a-z-]+)\s*:", " ".join(animated)))
    assert props <= {"transform", "opacity"}, props                     # transform + opacity only
    assert "prefers-reduced-motion" in css
    from app.main import pet_svg
    assert len(css.encode()) + len(part.encode()) + len(str(pet_svg("cat")).encode()) < 15_000
    home = TestClient(app).get("/").text
    slot = home[home.index('data-slot="companion"'):home.index("hero-anim__alt")]
    assert "&lt;" not in slot and "<svg" not in slot and "p-mouth-smile" in slot  # layers drawn in place, not escaped
