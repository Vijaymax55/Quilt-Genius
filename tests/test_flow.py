"""Sign-up to first question; progression; gates; spacing; coins and skips; pages."""
import re
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.content import get_content
from app.core.db import SessionLocal, now
from app.main import app
from app.core.models import (AssistanceEvent, Attempt, CoinLedger, GateAttempt, Learner, LearnSession, PasteEvent, Skip,
                        SpacingReview)

from conftest import H, answer, client_for, make_learner, right_answer, serve


def test_signup_to_first_question_no_dead_end(db):
    c = TestClient(app)
    base = {"first_name": "Asha", "last_name": "Rao", "email": "new@test.quilt"}
    assert "first and last name" in c.post("/signup", data={"email": "new@test.quilt", "password": "orange kettle rides"}).text
    r = c.post("/signup", data={**base, "password": "short"})
    assert "at least 10" in r.text
    r = c.post("/signup", data={**base, "password": "1234567890"})
    assert "too common" in r.text
    r = c.post("/signup", data={**base, "password": "orange kettle rides"}, follow_redirects=False)
    assert r.headers["location"] == "/welcome"
    assert c.get("/onboarding/1", follow_redirects=False).headers["location"] == "/welcome"
    page = c.get("/welcome").text
    assert "Choose your companion" in page and "Welcome, Asha" in page and "Mochi" in page  # suggested names
    assert "keep it friendly" in c.post("/welcome", data={"species": "owl", "name": "x" * 25}).text
    r = c.post("/welcome", data={"species": "owl", "name": "Mabel"})
    assert "Meet Mabel" in r.text
    l = db.scalar(select(Learner).where(Learner.email == "new@test.quilt"))
    db.refresh(l)
    assert (l.first_name, l.last_name, l.arm, l.entry_module, l.consent_version) == ("Asha", "Rao", "B", "M0", None)
    from app.research.instruments import BACKGROUND
    assert "About you" in c.get("/learn").text                      # one short step about the learner comes first
    r = c.post("/background", data={q["key"]: q["options"][0][0] for q in BACKGROUND})
    assert "Where shall we start?" in r.text and "/assess/pretest" in r.text
    r = c.get("/learn")
    assert r.status_code == 200 and "Check" in r.text and "Module 1 of 11" in r.text and 'class="pet-lane"' in r.text


def test_three_in_a_row_advances_and_wrong_resets(db):
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    topic = it["topic"]
    answer(c, it, True)
    ctx, it = serve(c, lid)
    answer(c, it, False)                          # resets the streak
    c.post("/api/move-on", headers=H, json={"item_id": it["id"]})
    for _ in range(3):
        ctx, it = serve(c, lid)
        if ctx == "comprehension":
            answer(c, it, True)
            ctx, it = serve(c, lid)
        assert it["topic"] == topic
        r = answer(c, it, True)
    assert "topic_advanced" in r["events"]
    ctx, it = serve(c, lid)
    assert it["topic"] != topic or ctx == "comprehension"


def _finish_module(c, lid, module="M0"):
    """Answer correctly until the module gate is served. Returns the gate item."""
    for _ in range(80):
        ctx, it = serve(c, lid)
        if ctx == "gate":
            return it
        answer(c, it, True)
    raise AssertionError("gate never served")


def test_gate_at_floor_unassisted_no_skip_no_coins_then_practice_open(db):
    lid = make_learner("B")
    c = client_for(lid)
    gate = _finish_module(c, lid)
    n = db.query(Attempt).filter(Attempt.learner_id == lid, Attempt.module == "M0", Attempt.context.in_(("practice", "interleave"))).count()
    assert n >= get_content().item_floor
    page = c.get("/learn").text
    assert 'id="skip"' not in page and "disabled aria-label" in page and 'id="panel"' not in page
    assert c.post("/api/assist", headers=H, json={"item_id": gate["id"]}).status_code == 403
    assert c.post("/api/chat", headers=H, json={"item_id": gate["id"], "message": "help"}).status_code == 403
    assert c.post("/api/skip", headers=H, json={"item_id": gate["id"]}).status_code == 403
    coins_before = db.query(CoinLedger).filter(CoinLedger.learner_id == lid).count()
    r = answer(c, gate, False)
    assert r["coins"] == 0 and r["pet"]["state"] == "idle" and "help" not in r
    assert db.query(CoinLedger).filter(CoinLedger.learner_id == lid).count() == coins_before
    # failing returns the learner to the weakest topic for three items, then re-gates
    for _ in range(3):
        ctx, it = serve(c, lid)
        assert ctx in ("practice", "interleave", "comprehension")
        answer(c, it, True)
    ctx, it = serve(c, lid)
    if ctx != "gate":
        gate2 = _finish_module(c, lid)
    else:
        gate2 = it
    r = answer(c, gate2, True)
    assert r["coins"] == 25 and r["pet"]["state"] == "proud" and r["module_complete"]
    assert db.query(GateAttempt).filter(GateAttempt.learner_id == lid, GateAttempt.gate_kind == "module").count() == 2
    ctx, it = serve(c, lid)
    assert it["module"] == "M1"


def test_coins_and_skip_rules(db):
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    r = answer(c, it, True)
    assert r["coins"] == 10
    ctx, it = serve(c, lid)
    assert c.post("/api/skip", headers=H, json={"item_id": it["id"], "seconds": 4}).status_code == 403  # 10 < 30
    for _ in range(3):
        ctx, it = serve(c, lid)
        if ctx == "comprehension":
            r = answer(c, it, True)
            assert r["coins"] == 0
            continue
        c.post("/api/assist", headers=H, json={"item_id": it["id"]})
        r = answer(c, it, True)
        assert r["coins"] == 4  # after a hint
    ctx, it = serve(c, lid)
    while ctx != "practice":
        answer(c, it, True)
        ctx, it = serve(c, lid)
    wrong = answer(c, it, False)
    assert wrong["coins"] == 0
    db.add(CoinLedger(learner_id=lid, delta=30, reason="correct_first", item_id="topup")); db.commit()
    bal = c.post("/api/skip", headers=H, json={"item_id": it["id"], "seconds": 12.5})
    assert bal.status_code == 200
    s = db.scalars(select(Skip).where(Skip.learner_id == lid)).one()
    assert s.coin_balance_before >= 30 and s.seconds_before_skip == 12.5 and s.tier == 3
    assert all(x.delta > 0 or x.reason == "skip" for x in db.scalars(select(CoinLedger).where(CoinLedger.learner_id == lid)))
    assert not db.scalars(select(Attempt).where(Attempt.learner_id == lid, Attempt.item_id == s.item_id, Attempt.correct.is_(True))).first()


def test_spaced_warmup_for_topics_passed_two_weeks_ago(db):
    lid = make_learner("A")
    db.add(SpacingReview(learner_id=lid, topic="m0_interpreter", interval_index=0, due_at=now() - timedelta(days=1), result="scheduled"))
    db.add(SpacingReview(learner_id=lid, topic="m1_types", interval_index=0, due_at=now() + timedelta(days=5), result="scheduled"))
    db.commit()
    c = client_for(lid)
    r = c.get("/learn")
    assert "Warm-up" in r.text
    ctx, it = serve(c, lid)
    assert ctx == "warmup" and it["topic"] == "m0_interpreter"
    res = answer(c, it, True)
    assert res["coins"] == 6
    last = db.scalars(select(SpacingReview).where(SpacingReview.learner_id == lid, SpacingReview.topic == "m0_interpreter")
                      .order_by(SpacingReview.id.desc())).first()
    assert last.result == "passed" and last.interval_index == 1
    ctx, it = serve(c, lid)
    assert ctx != "warmup"


def test_topic_advance_schedules_first_review_14_days_out(db):
    lid = make_learner("A")
    c = client_for(lid)
    for _ in range(6):
        ctx, it = serve(c, lid)
        answer(c, it, True)
    r = db.scalars(select(SpacingReview).where(SpacingReview.learner_id == lid)).first()
    assert r is not None and 13 <= (r.due_at - now()).days <= 14


def test_telemetry_paste_and_attempt_fields(db):
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    c.post("/api/paste", headers=H, json={"item_id": it["id"], "chars": 42, "source": "external", "text": "print(1)"})
    answer(c, it, True, {"first_keystroke_ms": 900, "edit_count": 7, "runs": 2, "active_ms": 41000, "idle_ms": 95000, "paste_count": 1})
    a = db.scalars(select(Attempt).where(Attempt.learner_id == lid)).one()
    assert (a.first_keystroke_ms, a.edit_count, a.runs_before_submit, a.active_ms, a.idle_ms, a.paste_count) == (900, 7, 2, 41000, 95000, 1)
    assert a.content_version == get_content().hash
    p = db.scalars(select(PasteEvent).where(PasteEvent.learner_id == lid)).one()
    assert p.chars == 42 and p.source == "external"
    r = c.post("/api/events", headers=H, json={"item_id": it["id"], "events": [{"type": "idle_start", "payload": {}},
                                                                                {"type": "pass", "payload": {}}]})
    assert r.json()["accepted"] == 1  # server-only types are refused from the browser


def test_exact_resume_and_draft(db):
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    c.post("/api/autosave", headers=H, json={"item_id": it["id"], "code": "half typed"})
    c2 = client_for(lid)
    ctx2, it2 = serve(c2, lid)
    assert it2["id"] == it["id"]


def test_public_pages_render_without_placeholders():
    c = TestClient(app)
    for path in ["/", "/about", "/journey", "/curriculum", "/privacy", "/terms", "/login", "/signup"]:
        r = c.get(path)
        assert r.status_code == 200, path
        assert not re.search(r"TODO|lorem|placeholder text|XX%|\[insert", r.text, re.I), path
        assert not re.search(r"testimonial|\d[\d,]* (learners|students) (have|already)", r.text, re.I), path
    assert "Content version" not in c.get("/curriculum").text  # no internal versioning in the product footer
    home = c.get("/").text
    assert "A modern way to learn Python for all your basic needs" in home and "How it works" in home
    assert not re.search(r"10 weeks|20-minute sessions|No coding background needed|Ship with AI", home)


def test_me_shows_the_person_not_the_pet():
    lid = make_learner("A", species="owl")
    c = client_for(lid)
    r = c.get("/me")
    assert r.status_code == 200 and "Your profile picture" in r.text and "/static/avatars/default.png" in r.text
    assert "Profile &amp; progress" in r.text and "Log out" in r.text and "Account settings" in r.text  # profile dropdown
    assert "leaderboard" not in r.text.lower() and "rank" not in r.text.lower() and "percentile" not in r.text.lower()
    assert c.get("/map").status_code == 200 and c.get("/pet").status_code == 200 and c.get("/settings").status_code == 200


def test_withdrawal_keeps_audit_trail(db):
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    answer(c, it, True)
    c.post("/settings/withdraw", data={"confirm": "withdraw"})
    db.expire_all()
    l = db.get(Learner, lid)
    assert l.withdrawn_at is not None
    assert db.query(Attempt).filter(Attempt.learner_id == lid).count() == 1
    assert c.get("/learn", follow_redirects=False).status_code == 303


def test_profile_avatar_name_and_pet_changes():
    lid = make_learner("B")
    c = client_for(lid)
    assert "first and last name" in c.post("/settings/profile", data={"first_name": "", "last_name": "X"}).text
    c.post("/settings/profile", data={"first_name": "Ravi", "last_name": "Kumar"})
    c.post("/settings/avatar", data={"avatar": "f"})                # old male/female choices now mean the one default
    r = c.get("/me").text
    assert "Ravi Kumar" in r and "/static/avatars/default.png" in r
    assert "Choose one of the pictures" in c.post("/settings/avatar", data={"avatar": "upload"}).text  # nothing uploaded yet
    c.post("/pet/species", data={"species": "bot"})
    c.post("/pet/rename", data={"name": "Bolt"})
    c.post("/pet/rename", data={"name": "Byte"})                  # renaming is no longer limited to once
    with SessionLocal() as s:
        l = s.get(Learner, lid)
        assert (l.pet_species, l.pet_name, l.avatar) == ("bot", "Byte", "default")


def test_no_research_wording_in_the_product_but_clicks_are_recorded():
    c = TestClient(app)
    assert c.get("/research", follow_redirects=False).status_code == 301
    for p in ("/", "/about", "/journey"):
        t = c.get(p).text
        assert "/research" not in t and "research study" not in t.lower()
    c.post("/signup", data={"first_name": "Lee", "last_name": "Chan", "email": "opt@test.quilt", "password": "orange kettle rides"})
    c.post("/welcome", data={"species": "cat", "name": "Mochi"})
    for p in ("/me", "/map", "/learn", "/pet", "/settings"):     # a product: nothing invites or mentions a study
        t = c.get(p).text.lower()
        assert 'id="study-invite"' not in t and "research study" not in t, p
    from app.research.instruments import BACKGROUND
    c.post("/background", data={q["key"]: q["options"][0][0] for q in BACKGROUND})
    privacy = c.get("/privacy").text
    assert "everyone who uses Quilt" in privacy and "link this data to your name" in privacy   # said plainly in one place
    assert "/privacy" in TestClient(app).get("/signup").text
    assert c.post("/api/track", headers=H, json={"events": [{"type": "click", "path": "/map", "target": "a Learn"}]}).json()["accepted"] == 1
    with SessionLocal() as s:
        l = s.scalar(select(Learner).where(Learner.email == "opt@test.quilt"))
        from app.core.models import TelemetryEvent
        assert s.query(TelemetryEvent).filter(TelemetryEvent.learner_id == l.id, TelemetryEvent.type == "ui_click").count() == 1
    assert c.get("/study", follow_redirects=False).headers["location"] == "/privacy"
    c.post("/study/leave")
    with SessionLocal() as s:
        l = s.scalar(select(Learner).where(Learner.email == "opt@test.quilt"))
        assert l.research_choice == "left" and l.consent_version is None and l.withdrawn_at is None  # account kept
    assert c.get("/learn").status_code == 200


def test_help_has_three_steps_and_the_answer_comes_only_in_words():
    from app.ai import llm
    from app.learning import fading
    c = get_content()
    for it in (i for tp in c.topics for i in c.practice_items(tp)):
        one, two, three = (fading.build(it, n, pet="Pip") for n in (1, 2, 3))
        assert [x["kind"] for x in (one, two, three)] == fading.STEPS
        assert not fading.leaks(it, one["text"]) and not fading.leaks(it, two["text"]), it["id"]
        assert three["text"].strip() and "```" not in three["text"]
        if it["type"] in ("write_code", "fix_defect"):
            told = re.sub(r'"[^"]*"', "", three["text"])                      # quoted text from the task is fine
            assert not re.search(r"\w\(|\s=\s|==", told), (it["id"], told)    # nothing to copy into the editor
        elif it["type"] == "predict_output":
            assert all(ln in three["text"] for ln in it["answer"].splitlines()), it["id"]
    assert fading.step_for(0) == 1 and fading.step_for(1) == 2 and fading.step_for(2) == 3 and fading.step_for(9) == 3
    assert llm.has_code("total = 1")


def test_the_pet_never_writes_new_code_but_may_point_at_code_on_screen():
    from app.ai.llm import on_screen, validate
    it = get_content().items["m3.while.05"]
    for bad in ("Check `stock >= 3` each time.", "keep going until stock < 3", "Use `while stock`:\n    stop", "orders = orders + 1"):
        assert validate(bad, it["solution"], on_screen(it)), bad
    mine = {**it, "learner_code": "while stock > 3:"}
    assert validate("Look at `stock > 3` again: what happens at exactly 3?", it["solution"], on_screen(mine)) is None   # their own code
    for ok in ("Keep going while there are at least 3 left.", "Look at `stock = 10` first.", "Try `len()` or `.append()`.", "`orders` counts them."):
        assert validate(ok, it["solution"], on_screen(it)) is None, ok


def test_a_slow_model_never_keeps_the_learner_waiting(db, monkeypatch):
    from app.ai import llm
    from app.core.config import settings
    waits = []

    def slow(msgs, **kw):
        waits.append(kw["timeout"])
        raise llm.LLMUnavailable("timeout")
    monkeypatch.setattr(llm, "_call", slow)
    learner = db.get(Learner, make_learner("B"))
    out = llm.chat(db, learner, get_content().items["m3.while.05"], 1, "why?", [], "Pip", "ready step")
    assert out["text"] == "ready step" and out["source"] == "fallback" and len(waits) == 1 and waits[0] <= settings.chat_wait <= 15


def test_the_pet_sees_the_learners_answer_and_the_correct_notes():
    from app.ai.llm import _chat_messages
    it = get_content().items["m3.while.05"]
    msgs = _chat_messages({**it, "learner_code": "while stock > 3:"}, 1, "why is it wrong?", [], "Pip")
    assert "while stock > 3:" in msgs[1]["content"] and it["hints"]["conceptual"] in msgs[0]["content"]
    assert "stock >= 3" not in msgs[0]["content"] + msgs[1]["content"]          # the answer itself is not handed over early
    assert "have not written an answer yet" in _chat_messages(it, 1, "help me", [], "Pip")[0]["content"]
