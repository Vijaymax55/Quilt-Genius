"""Research-integrity invariants: arms, fading, logging-before-render, LLM guards, append-only, export, replay."""
import re
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from app.learning import learn, policy
from app.ai import llm
from app.core.content import Content, get_content
from app.core.db import SessionLocal
from app.core.events import AssistanceLogError, log_assistance
from app.learning.fading import build
from app.core.models import (AssistanceEvent, Attempt, JudgedResponse, Learner, LearnSession, LLMCall, TierTransition)
from app.research.scheduling import integrity_violations

from conftest import H, ROOT, answer, client_for, current, make_learner, right_answer, serve


def _strip_panel(html: str) -> str:
    html = re.sub(r'<aside class="panel".*?</aside>', "", html, flags=re.S)
    return html


def test_arm_a_and_b_pages_differ_only_in_assistance_panel():
    a, b = make_learner("A", "cat", "Pip"), make_learner("B", "cat", "Pip")
    ca, cb = client_for(a), client_for(b)
    ha, hb = ca.get("/learn").text, cb.get("/learn").text
    assert current(a)[1] == current(b)[1]
    assert ha != hb                                     # the panel content differs (tier framing)...
    assert _strip_panel(ha) == _strip_panel(hb)         # ...and nothing else does


def test_assistance_identical_across_species_apart_from_name():
    it = get_content().items["m1.var.02"]
    for tier in (1, 2, 3, 4, 5):
        outs = []
        for name in ("Pip", "Juniper"):
            o = build(it, tier, pet=name, served=[])
            outs.append(repr(o).replace(name, "{pet}"))
        assert outs[0] == outs[1]
    la, lb = make_learner("B", "cat", "Pip"), make_learner("B", "bot", "Pip")
    ca, cb = client_for(la), client_for(lb)
    ca.get("/learn"), cb.get("/learn")
    ra = ca.post("/api/assist", headers=H, json={"item_id": current(la)[1]}).json()
    rb = cb.post("/api/assist", headers=H, json={"item_id": current(lb)[1]}).json()
    ra.pop("event_id"), rb.pop("event_id")
    assert ra == rb


def _simulate(lid, n=40, wrong_every=3):
    c = client_for(lid)
    for i in range(n):
        ctx, it = serve(c, lid)
        if it is None:
            break  # reached a module whose content is still being written
        if ctx in ("practice", "interleave", "warmup") and i % 2 == 0:
            r = c.post("/api/assist", headers=H, json={"item_id": it["id"]}).json()
            if r.get("question"):
                q = it["questions"][r["question"]["index"]]
                c.post("/api/question", headers=H, json={"item_id": it["id"], "index": r["question"]["index"], "answer": q["accept"][0]})
        ok = i % wrong_every != 0 or ctx == "gate"
        res = answer(c, it, ok)
        if not res["correct"] and ctx in ("practice", "interleave", "warmup"):
            c.post("/api/move-on", headers=H, json={"item_id": it["id"]})
    return c


def test_arm_a_tier_never_changes():
    lid = make_learner("A")
    _simulate(lid, 60)
    with SessionLocal() as db:
        rows = db.scalars(select(TierTransition).where(TierTransition.learner_id == lid)).all()
        assert rows and all(r.tier_after == 3 and r.trigger == "entry_routing" for r in rows)
        assert all(a.tier in (3, None) for a in db.scalars(select(Attempt).where(Attempt.learner_id == lid)))
        assert not integrity_violations(db)


def test_arm_b_fades_only_on_take_up_and_escalates_only_on_failure():
    lid = make_learner("B")
    _simulate(lid, 60)
    with SessionLocal() as db:
        rows = db.scalars(select(TierTransition).where(TierTransition.learner_id == lid).order_by(TierTransition.id)).all()
        moves = [r for r in rows if r.tier_before is not None]
        assert moves, "Arm B tier never moved"
        for r in moves:
            if r.tier_after > r.tier_before:
                assert r.trigger == "take_up" and r.evidence.split(":")[0] in policy.TAKE_UP_EVIDENCE
            else:
                assert r.trigger == "failed_decision" and r.evidence.startswith("wrong:")
            assert abs(r.tier_after - r.tier_before) == 1
        # never above 3 in a topic before its comprehension gate was passed
        for r in moves:
            if r.tier_after > 3:
                assert policy.comprehension_passed(db, db.get(Learner, lid), r.topic)
        assert not integrity_violations(db)


def test_silence_never_fades():
    lid = make_learner("B")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    for _ in range(3):
        c.post("/api/assist", headers=H, json={"item_id": it["id"]})
    c.post("/api/events", headers=H, json={"item_id": it["id"], "events": [{"type": "panel_close", "payload": {}}]})
    with pytest.raises(ValueError):
        with SessionLocal() as db:
            policy.on_take_up(db, db.get(Learner, lid), it["topic"], "panel_closed")
    with SessionLocal() as db:
        assert not db.scalars(select(TierTransition).where(TierTransition.learner_id == lid, TierTransition.trigger == "take_up")).first()


def test_engaged_resolved_for_every_assistance_event():
    lid = make_learner("B")
    _simulate(lid, 30)
    with SessionLocal() as db:
        cur = (db.get(Learner, lid).current_item_id or ":").split(":", 1)[1]
        evs = db.scalars(select(AssistanceEvent).where(AssistanceEvent.learner_id == lid)).all()
        assert evs
        unresolved = [e for e in evs if e.engaged is None and e.item_id != cur]
        assert not unresolved, [(e.item_id, e.assistance_kind) for e in unresolved]
        assert all(e.engagement_evidence for e in evs if e.engaged is not None)


def test_assistance_is_logged_before_render_and_withheld_on_failure(monkeypatch):
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    from app.core import events as ev_mod

    def boom(*a, **k):
        raise AssistanceLogError("db down")
    monkeypatch.setattr(learn, "log_assistance", boom)
    with pytest.raises(AssistanceLogError):
        c.post("/api/assist", headers=H, json={"item_id": it["id"]})
    monkeypatch.undo()
    r = c.post("/api/assist", headers=H, json={"item_id": it["id"]}).json()
    with SessionLocal() as db:
        ev = db.get(AssistanceEvent, r["event_id"])
        assert ev and ev.payload_hash and ev.trigger == "request"


def test_no_assistance_on_assessment_at_route_level():
    lid = make_learner("A")
    c = client_for(lid)
    for kind in ("pretest", "post_unassisted", "delayed"):
        it = None
        r = c.post("/api/assess/chat", headers=H, json={"item_id": "pre.01", "message": "help"})
        assert r.status_code == 403
    c.get("/assess/pretest")
    assert c.post("/api/assist", headers=H, json={"item_id": "pre.01"}).status_code == 403
    assert c.post("/api/skip", headers=H, json={"item_id": "pre.01"}).status_code == 403
    assert 'id="skip"' not in c.get("/assess/pretest").text


def test_assistant_cannot_write_into_editor():
    js = "".join((ROOT / "app" / "static" / "js" / f).read_text() for f in ("learn.js", "item.js"))
    assert "setValue" not in js and "insertText" not in js and "execCommand" not in js
    html = (ROOT / "app" / "templates" / "learn" / "learn.html").read_text()
    assert re.search(r"apply|copy code|insert", html, re.I) is None
    assert 'oncopy="return false"' in html


def test_validator_rejects_code_at_tier3_plus_and_falls_back(monkeypatch):
    assert llm.validate("Look at line 3: what is total?", 3, "total = a * b") is None
    for bad in ("Try `total = price * qty`", "```python\nprint(1)\n```", "    for x in items:", "Use print(total)"):
        assert llm.validate(bad, 3, "") is not None
    assert llm.validate("the line total equals price times quantity", 4, "total = price * quantity") is None
    assert llm.validate("write total = price * quantity", 1, "total = price * quantity") == "reveals_solution"

    calls = []

    def fake_call(msgs, **kw):
        calls.append(1)
        return llm.Completion("Sure: ```total = price * quantity```", "fake-model", 10, 10, 5)
    monkeypatch.setattr(llm, "_call", fake_call)
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    r = c.post("/api/chat", headers=H, json={"item_id": it["id"], "message": "just tell me the answer"}).json()
    assert len(calls) == 2 and r["source"] == "fallback" and "```" not in r["text"] and not llm.has_code(r["text"])
    with SessionLocal() as db:
        call = db.scalars(select(LLMCall).where(LLMCall.learner_id == lid)).all()[-1]
        assert call.degraded == "validator" and call.validator_rejections == 2


def test_degrades_to_authored_hints_when_api_down():
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    r = c.post("/api/chat", headers=H, json={"item_id": it["id"], "message": "what now?"}).json()
    assert r["source"] == "fallback" and r["text"] in (it["hints"]["conceptual"], it["hints"]["locational"], it["hints"]["specific"])
    with SessionLocal() as db:
        ev = db.get(AssistanceEvent, r["event_id"])
        assert ev.source == "fallback" and ev.assistance_kind == "llm_chat"
        assert db.scalars(select(LLMCall).where(LLMCall.learner_id == lid, LLMCall.ok.is_(False))).first()


def test_judged_responses_persist_versions_and_cache():
    lid = make_learner("A")
    c = client_for(lid)
    for _ in range(25):
        ctx, it = serve(c, lid)
        answer(c, it, True)
        if ctx == "comprehension":
            break
    with SessionLocal() as db:
        jr = db.scalars(select(JudgedResponse).where(JudgedResponse.learner_id == lid, JudgedResponse.field == "explanation")).first()
        assert jr and jr.model and jr.prompt_version == llm.JUDGE_PROMPT_VERSION and jr.rubric_version == "1.0" and jr.cache_key
        assert jr.solo_level == "relational"


def test_judge_uses_structured_outputs_at_temperature_zero(monkeypatch):
    seen = {}

    def fake_call(msgs, **kw):
        seen.update(kw)
        return llm.Completion('{"solo_level":"relational","justification":"ok","confidence":0.9}', "gpt-pinned", 50, 20, 300)
    monkeypatch.setattr(llm, "_call", fake_call)
    lid = make_learner("A")
    item = get_content().items["m1.var.cg"]
    with SessionLocal() as db:
        l = db.get(Learner, lid)
        r1 = llm.judge(db, l, item, "It tracks a balance of 80 after changes", "explanation", get_content().rubrics["solo_explain"])
        r2 = llm.judge(db, l, item, "it tracks a balance  of 80 after changes!", "explanation", get_content().rubrics["solo_explain"])
        db.commit()
        assert seen["temperature"] == 0 and seen["response_format"]["type"] == "json_schema"
        assert r1["source"] == "llm" and r2["source"] == "cache" and r1["model"] == "gpt-pinned"
        rows = db.scalars(select(JudgedResponse).where(JudgedResponse.learner_id == lid)).all()
        assert [r.cached for r in rows] == [False, True] and rows[0].prompt_tokens == 50 and rows[0].raw_response


def test_append_only_tables():
    lid = make_learner("A")
    c = client_for(lid)
    ctx, it = serve(c, lid)
    answer(c, it, True)
    with SessionLocal() as db:
        a = db.scalars(select(Attempt).where(Attempt.learner_id == lid)).first()
        a.correct = False
        with pytest.raises(RuntimeError):
            db.commit()
        db.rollback()
        a = db.scalars(select(Attempt).where(Attempt.learner_id == lid)).first()
        db.delete(a)
        with pytest.raises(RuntimeError):
            db.commit()


def test_openai_key_never_committed_or_logged(caplog):
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    pat = re.compile(r"sk-(proj-)?[A-Za-z0-9_\-]{20,}")
    for f in files:
        p = ROOT / f
        if p.is_file() and p.stat().st_size < 2_000_000:
            assert not pat.search(p.read_text(errors="ignore")), f
    ignored = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    assert ignored == ".env"
    from app.core.config import settings
    assert "openai_api_key" not in repr(settings)
    assert not pat.search(caplog.text)


def test_check_content_passes_and_fails_on_malformed(tmp_path):
    import shutil
    from scripts.check_content import check
    assert check(ROOT / "content") == []
    bad = tmp_path / "content"
    shutil.copytree(ROOT / "content", bad)
    p = next((bad / "items" / "M0" / "m0_interpreter").glob("*.yaml"))
    p.write_text(p.read_text().replace("hints:", "hintz:"))
    assert any("missing hints" in e for e in check(bad))


def test_export_and_replay(tmp_path):
    lid = make_learner("B")
    c = _simulate(lid, 12)
    from scripts.export import export
    counts = export(tmp_path)
    for name in ("learner", "attempt", "assistance_event", "tier_transition", "spacing_review", "data_dictionary"):
        assert (tmp_path / f"{name}.csv").exists()
    text = (tmp_path / "attempt.csv").read_text()
    assert "pseudo_id" in text.splitlines()[0] and "@test.quilt" not in text
    assert "@" not in (tmp_path / "learner.csv").read_text()
    dd = (tmp_path / "data_dictionary.csv").read_text()
    assert "engaged" in dd and "Learner engaged" in dd
    from scripts.replay import reconstruct
    with SessionLocal() as db:
        sid = db.scalars(select(LearnSession).where(LearnSession.learner_id == lid)).first().id
        tl = reconstruct(db, sid)
    kinds = {r["kind"] for r in tl}
    assert {"attempt", "assistance"} <= kinds
    assert any(r["kind"] == "assistance" and r["text"] for r in tl)
