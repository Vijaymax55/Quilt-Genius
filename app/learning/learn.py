"""The learning loop: what is on screen, submitting an answer, asking for help, skipping.

Order of service each session: spaced warm-ups -> module gate (when ready) -> comprehension gate (when due) -> practice.
Assistance is only ever produced through `assist`, which logs the event before returning anything.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning import adaptive, economy, fading, policy, spacing
from app.ai import llm
from app.companion import pets
from app.core.content import Content, get_content, public_item
from app.core.db import now
from app.core.events import log_assistance, resolve_engagement, telemetry
from app.learning.grading import grade_item
from app.core.models import AssistanceEvent, AssistancePayload, Attempt, Draft, Enrolment, GateAttempt, LearnSession, Learner
from app.core.strings import t

_WARMING: set = set()
_WARM_LOCK = threading.Lock()
NO_ASSIST_CONTEXTS = {"gate", "comprehension", "pretest", "post_unassisted", "delayed"}
SESSION_GAP_MIN = 30


class AssistanceDisabled(PermissionError):
    pass


# --------------------------------------------------------------- session ---

def current_session(db: Session, learner: Learner) -> LearnSession:
    s = db.scalars(select(LearnSession).where(LearnSession.learner_id == learner.id).order_by(LearnSession.id.desc()).limit(1)).first()
    if s is None or (now() - s.last_seen_at).total_seconds() > SESSION_GAP_MIN * 60:
        s = LearnSession(learner_id=learner.id, warmup_ids=spacing.warmup_items(db, learner.id, get_content()))
        db.add(s)
        db.flush()
        if not db.scalar(select(Enrolment).where(Enrolment.learner_id == learner.id)):
            db.add(Enrolment(learner_id=learner.id))
    s.last_seen_at = now()
    learner.last_active_at = now()
    return s


# ---------------------------------------------------------------- screen ---

@dataclass
class Screen:
    kind: str                      # item | no_content | programme_end
    item: dict | None = None
    context: str = "practice"
    tier: int | None = None
    intro: str = ""
    module: dict | None = None
    topic: dict | None = None
    position: int = 0
    floor: int = 10
    draft: str = ""

    @property
    def assistance_enabled(self) -> bool:
        return self.context not in NO_ASSIST_CONTEXTS

    @property
    def skip_allowed(self) -> bool:
        return self.context in economy.SKIPPABLE_CONTEXTS and not (self.item or {}).get("comprehension_gate")


def _pending(learner: Learner) -> tuple[str, str] | None:
    if learner.current_item_id and ":" in learner.current_item_id:
        ctx, iid = learner.current_item_id.split(":", 1)
        return ctx, iid
    return None


def _set_current(learner: Learner, context: str, item_id: str | None) -> None:
    learner.current_item_id = f"{context}:{item_id}" if item_id else None


def tier_for(db: Session, learner: Learner, content: Content, item: dict, context: str) -> int | None:
    if context in NO_ASSIST_CONTEXTS:
        return None
    m = content.module_by_id[item["module"]]
    return policy.ensure_tier(db, learner, item["topic"], module_entry_tier=m["entry_tier"],
                              competent=item["topic"] in adaptive.competent_topics(db, learner.id))


def _comprehension_due(db: Session, learner: Learner, content: Content, topic: str) -> dict | None:
    it = content.comprehension_item(topic)
    if it is None or policy.comprehension_passed(db, learner, topic):
        return None
    tp = adaptive.topic_progress(db, learner.id, topic)
    if tp.correct < 2:
        return None
    last = db.scalars(select(Attempt).where(Attempt.learner_id == learner.id, Attempt.item_id == it["id"])
                      .order_by(Attempt.id.desc()).limit(1)).first()
    if last is not None:
        since = db.query(Attempt).filter(Attempt.learner_id == learner.id, Attempt.topic == topic, Attempt.id > last.id).count()
        if since < 3:
            return None
    return it


def screen(db: Session, learner: Learner, sess: LearnSession) -> Screen:
    content = get_content()
    pend = _pending(learner)
    if pend and pend[1] in content.items:
        ctx, iid = pend
        return _make(db, learner, content, content.items[iid], ctx)
    # 1. spaced warm-ups
    done_warm = {a for (a,) in db.execute(select(Attempt.item_id).where(Attempt.session_id == sess.id, Attempt.context == "warmup")).all()}
    for iid in sess.warmup_ids or []:
        if iid not in done_warm and iid in content.items:
            _set_current(learner, "warmup", iid)
            return _make(db, learner, content, content.items[iid], "warmup", intro=t("warmup.intro", learner.pet_name))
    # 2. module
    mod = adaptive.current_module(db, learner, content)
    if adaptive.programme_done(db, learner, content):
        return Screen("programme_end")
    if not content.has_content(mod):
        return Screen("no_content", module=content.module_by_id[mod])
    status = adaptive.module_status(db, learner, content, mod)
    if status["gate_ready"]:
        # Rotate through the module's gate variants, so a learner who fails never meets the same gate item again
        # (until every variant has been used).
        tries = db.query(GateAttempt).filter(GateAttempt.learner_id == learner.id, GateAttempt.module == mod,
                                             GateAttempt.gate_kind == "module").count()
        gs = content.gates[mod]
        g = gs[tries % len(gs)]
        _set_current(learner, "gate", g["id"])
        adaptive.decision(db, learner.id, "gate_ready", {"count": status["count"], "all_advanced": status["all_advanced"]}, {"gate": g["id"]})
        return _make(db, learner, content, g, "gate", intro=t("gate.intro", learner.pet_name, module=content.module_by_id[mod]["title"]))
    topic = adaptive.current_topic(db, learner, content, status)
    comp = _comprehension_due(db, learner, content, topic)
    if comp:
        _set_current(learner, "comprehension", comp["id"])
        return _make(db, learner, content, comp, "comprehension", intro=t("comprehension.intro", learner.pet_name))
    n = db.query(Attempt).filter(Attempt.session_id == sess.id, Attempt.context.in_(("practice", "interleave"))).count()
    it, ctx, _ = adaptive.next_practice(db, learner, content, status, n)
    if it is None:
        return Screen("no_content", module=content.module_by_id[mod])
    _set_current(learner, ctx, it["id"])
    intro = t("gate.fail", learner.pet_name, topic=content.topics[status["remediation"]["topic"]]["title"]) if status["remediation"] else ""
    return _make(db, learner, content, it, ctx, intro=intro)


def _warm_help(learner_id: int, item: dict, tier: int | None) -> None:
    """Prepare the 'I'm stuck' nudge for this item in the background while the learner reads it, so that asking
    for help answers instantly. Nothing is shown unless the learner asks. Skipped with no live model."""
    from app.core.config import settings
    if tier is None or tier >= 5 or settings.use_stub_llm or not item.get("hints"):
        return
    key = (item["id"], tier)
    with _WARM_LOCK:
        if key in _WARMING:
            return
        _WARMING.add(key)

    def run():
        from app.core.db import SessionLocal
        try:
            with SessionLocal() as db:
                llm.prepare_hint(db, learner_id, item, tier)
        except Exception:  # noqa: BLE001  (best effort: help still works live if this fails)
            pass
        finally:
            with _WARM_LOCK:
                _WARMING.discard(key)

    threading.Thread(target=run, name=f"warm-{item['id']}", daemon=True).start()


def _make(db, learner, content, item, ctx, intro="") -> Screen:
    mod = content.module_by_id[item["module"]]
    status_count = adaptive.module_practice_count(db, learner.id, content, item["module"])
    d = db.get(Draft, {"learner_id": learner.id, "item_id": item["id"]})
    tier = tier_for(db, learner, content, item, ctx)
    _warm_help(learner.id, item, tier)
    return Screen("item", item=item, context=ctx, tier=tier, intro=intro, module=mod,
                  topic=content.topics[item["topic"]], position=min(status_count + 1, max(content.item_floor, status_count + 1)),
                  floor=content.item_floor, draft=(d.code if d else item.get("starter", "")))


# ---------------------------------------------------------------- assist ---

def served_kinds(db: Session, learner_id: int, item_id: str) -> list[str]:
    return [k for (k,) in db.execute(select(AssistanceEvent.assistance_kind).where(
        AssistanceEvent.learner_id == learner_id, AssistanceEvent.item_id == item_id).order_by(AssistanceEvent.id)).all()]


def attempt_no(db: Session, learner_id: int, item_id: str) -> int:
    return db.query(Attempt).filter(Attempt.learner_id == learner_id, Attempt.item_id == item_id).count() + 1


def _require_assist(learner: Learner, item_id: str) -> tuple[str, dict]:
    pend = _pending(learner)
    content = get_content()
    if not pend or pend[1] != item_id or item_id not in content.items:
        raise AssistanceDisabled("not the current item")
    ctx = pend[0]
    if ctx in NO_ASSIST_CONTEXTS:
        raise AssistanceDisabled("assistance is disabled on this item")
    return ctx, content.items[item_id]


def assist(db: Session, learner: Learner, sess: LearnSession, item_id: str, trigger: str = "request") -> dict:
    """Next piece of authored assistance at the learner's tier. Logged before it is returned."""
    ctx, item = _require_assist(learner, item_id)
    content = get_content()
    tier = tier_for(db, learner, content, item, ctx)
    pet = learner.pet_name or "Your companion"
    piece = fading.build(item, tier, pet=pet, served=served_kinds(db, learner.id, item_id))
    if piece is None:
        piece = {"kind": "none", "text": t("tier.5", pet) if tier >= 5 else t("panel.no_more_hints", pet), "question": None}
    shown = piece["text"] + (("\n" + piece["question"]["ask"]) if piece.get("question") else "")
    ev = log_assistance(db, learner, session_id=sess.id, module=item["module"], topic=item["topic"], item_id=item_id,
                        attempt_no=attempt_no(db, learner.id, item_id), tier_before=tier, tier_after=tier,
                        trigger=trigger, kind=piece["kind"], source="authored", text=shown,
                        engaged=False if piece["kind"] == "none" else None,
                        evidence="nothing_to_engage_with" if piece["kind"] == "none" else None)
    return {"event_id": ev.id, "kind": piece["kind"], "text": piece["text"], "question": piece.get("question"),
            "framing": t(f"tier.{tier}", pet), "tier_words": t(f"tier.{tier}", pet), "pet": pet}


def answer_question(db: Session, learner: Learner, sess: LearnSession, item_id: str, index: int, answer: str) -> dict:
    ctx, item = _require_assist(learner, item_id)
    ok = fading.check_answer(item, index, answer)
    telemetry(db, learner.id, "diagnostic_answer", {"index": index, "correct": ok, "text": answer[:500]}, session_id=sess.id, item_id=item_id)
    pet = learner.pet_name
    if ok:
        resolve_engagement(db, learner.id, item_id, True, f"diagnostic_answer:{index}")
        policy.on_take_up(db, learner, item["topic"], f"diagnostic_answer:{item_id}#{index}")
    return {"correct": ok, "text": t("panel.question_right" if ok else "panel.question_wrong", pet)}


def chat(db: Session, learner: Learner, sess: LearnSession, item_id: str, message: str, code: str) -> dict:
    ctx, item = _require_assist(learner, item_id)
    from app.core.config import settings
    content = get_content()
    tier = tier_for(db, learner, content, item, ctx)
    pet = learner.pet_name or "Your companion"
    used_item = db.query(AssistanceEvent).filter(AssistanceEvent.learner_id == learner.id, AssistanceEvent.item_id == item_id,
                                                 AssistanceEvent.assistance_kind == "llm_chat").count()
    if used_item >= settings.chat_turns_per_item or sess.chat_turns >= settings.chat_turns_per_session:
        telemetry(db, learner.id, "chat_cap_hit", {"per_item": used_item, "per_session": sess.chat_turns}, session_id=sess.id, item_id=item_id)
        return {"text": t("panel.chat_cap", pet), "source": "authored", "capped": True}
    hist_rows = db.execute(select(AssistancePayload.learner_text, AssistancePayload.text).join(
        AssistanceEvent, AssistanceEvent.id == AssistancePayload.event_id).where(
        AssistanceEvent.learner_id == learner.id, AssistanceEvent.item_id == item_id,
        AssistanceEvent.assistance_kind == "llm_chat").order_by(AssistanceEvent.id)).all()
    history = []
    for lt, txt in hist_rows:
        history += [{"role": "user", "content": lt or ""}, {"role": "assistant", "content": txt}]
    if history:
        history[-1]["code"] = code
    fb = fading.build(item, min(tier, 4), pet=pet, served=served_kinds(db, learner.id, item_id)) if tier < 5 else None
    fallback = (fb["text"] or (fb.get("question") or {}).get("ask", "")) if fb else t("tier.5", pet)
    if not fallback.strip() and fb and fb.get("question"):
        fallback = fb["question"]["ask"]
    import time
    t0 = time.monotonic()
    out = llm.chat(db, learner, {**item, "learner_code": code}, tier, message, history, pet, fallback or t("panel.no_more_hints", pet))
    if fading.leaks(item, out["text"]):  # the companion gets you close, never to the exact answer
        out = {**out, "text": fading.nudge(item, out["text"], pet), "degraded": "answer_withheld"}
    sess.chat_turns += 1
    ev = log_assistance(db, learner, session_id=sess.id, module=item["module"], topic=item["topic"], item_id=item_id,
                        attempt_no=attempt_no(db, learner.id, item_id), tier_before=tier, tier_after=tier, trigger="request",
                        kind="llm_chat", source=out["source"], text=out["text"], learner_text=message[:4000],
                        latency_ms=int((time.monotonic() - t0) * 1000))
    return {"event_id": ev.id, "text": out["text"], "source": out["source"], "degraded": out.get("degraded")}


# ---------------------------------------------------------------- submit ---

def submit(db: Session, learner: Learner, sess: LearnSession, item_id: str, answer: dict, tele: dict) -> dict:
    content = get_content()
    pend = _pending(learner)
    if not pend or pend[1] != item_id:
        raise PermissionError("not the current item")
    ctx = pend[0]
    item = content.items[item_id]
    tier = tier_for(db, learner, content, item, ctx)
    prior = served_kinds(db, learner.id, item_id)
    hint_taken = any(k != "none" for k in prior)
    n = attempt_no(db, learner.id, item_id)
    rubric = content.rubrics.get(item.get("rubric") or "", {})
    from app.learning.grading import MarkingUnavailable
    try:
        res = grade_item(item, {**answer, "learner_pseudo": learner.pseudo_id},
                         judge=lambda it, text, field: llm.judge(db, learner, it, text, field, rubric), rubrics=content.rubrics)
    except MarkingUnavailable:
        telemetry(db, learner.id, "marking_unavailable", {"type": item["type"]}, session_id=sess.id, item_id=item_id)
        resolve_engagement(db, learner.id, item_id, False, "marking_unavailable")
        _set_current(learner, ctx, None)
        return {"correct": False, "unavailable": True, "score": 0, "verdict": {}, "coins": 0, "events": [], "next": "next",
                "feedback": "This one can't be marked right now, so it doesn't count. Here's another question.",
                "stdout": "", "stderr": "", "balance": economy.balance(db, learner.id)}
    a = Attempt(learner_id=learner.id, session_id=sess.id, module=item["module"], topic=item["topic"], item_id=item_id,
                item_type=item["type"], context=ctx, attempt_no=n, tier=tier, correct=res.correct, score=res.score,
                hint_taken=hint_taken, answer_text=_answer_text(answer), verdict_json=res.verdict, stdout=res.stdout,
                stderr=res.stderr, runtime_ms=res.runtime_ms, content_version=content.hash,
                first_keystroke_ms=_int(tele.get("first_keystroke_ms")), edit_count=_int(tele.get("edit_count")),
                runs_before_submit=_int(tele.get("runs")), active_ms=_int(tele.get("active_ms")),
                idle_ms=_int(tele.get("idle_ms")), paste_count=_int(tele.get("paste_count")))
    db.add(a)
    db.flush()
    out = {"correct": res.correct, "score": res.score, "verdict": _public_verdict(res.verdict),
           "feedback": t(res.feedback_key, learner.pet_name, **res.feedback_args), "stdout": res.stdout,
           "stderr": res.stderr, "coins": 0, "events": [], "next": "retry"}
    if ctx in ("gate", "comprehension"):
        return _after_gate(db, learner, content, item, ctx, a, res, out)

    adaptive.update_mastery(db, learner.id, item["topic"], res.correct, item["difficulty"], a.id)
    before = adaptive.topic_progress(db, learner.id, item["topic"])
    # engagement and fading
    if prior:
        if res.correct:
            ev = {"trace_state": "corrected_trace", "explain_plain": "passing_explanation"}.get(item["type"])
            resolve_engagement(db, learner.id, item_id, True, ev or "correct_after_assistance")
            if ev:
                policy.on_take_up(db, learner, item["topic"], f"{ev}:{item_id}")
        else:
            resolve_engagement(db, learner.id, item_id, False, "incorrect_after_assistance")
    if not res.correct:
        policy.on_failed_decision(db, learner, item["topic"], f"wrong:{item_id}#{n}")
    # coins
    aw = economy.award_for(ctx, res.correct, n == 1, hint_taken)
    if aw:
        economy.award(db, learner.id, aw[0], aw[1], item_id)
        out["coins"] = aw[0]
    if ctx == "warmup":
        spacing.on_review(db, learner.id, item["topic"], item_id, res.correct)
    # pet
    if res.correct:
        _set_current(learner, ctx, None)
        out["next"] = "next"
        if before.advanced and before.streak == 3:
            spacing.on_topic_advanced(db, learner.id, item["topic"])
            adaptive.decision(db, learner.id, "advance_topic", {"topic": item["topic"], "streak": 3}, {"advanced": True})
            out["pet"] = pets.react(db, learner, "streak")
            out["events"].append("topic_advanced")
        else:
            out["pet"] = pets.react(db, learner, "correct", variant=a.id)
    else:
        out["pet"] = pets.react(db, learner, "wrong")
        # the concerned beat carries the help: the most useful thing at this tier, logged as assistance
        if tier is not None and tier < 5:
            try:
                out["help"] = assist(db, learner, sess, item_id, trigger="failure")
            except Exception:  # noqa: BLE001  (assistance withheld if it cannot be logged)
                out["help"] = None
    out["balance"] = economy.balance(db, learner.id)
    db.query(Draft).filter(Draft.learner_id == learner.id, Draft.item_id == item_id).delete() if res.correct else None
    return out


def _after_gate(db, learner, content, item, ctx, a, res, out) -> dict:
    db.add(GateAttempt(learner_id=learner.id, module=item["module"], gate_kind="module" if ctx == "gate" else "comprehension",
                       topic=item["topic"] if ctx == "comprehension" else None, item_id=item["id"], attempt_id=a.id,
                       passed=res.correct))
    db.flush()
    _set_current(learner, ctx, None)
    out["next"] = "next"
    if ctx == "comprehension":
        out["pet"] = pets.react(db, learner, "correct" if res.correct else "assessment")
        return out
    if res.correct:
        economy.award(db, learner.id, economy.AWARD["module_complete"], "module_complete", None)
        out["coins"] = economy.AWARD["module_complete"]
        out["pet"] = pets.react(db, learner, "gate_passed")
        m = content.module_by_id[item["module"]]
        out["module_complete"] = t("module.done", learner.pet_name, objective=m["objective"])
        adaptive.decision(db, learner.id, "module_unlock", {"module": item["module"]}, {"next": content.next_module(item["module"])})
    else:
        out["pet"] = pets.react(db, learner, "assessment")  # neutral: the pet never softens a gate
        st = adaptive.module_status(db, learner, content, item["module"])
        adaptive.decision(db, learner.id, "gate_fail_remediate", {"module": item["module"]}, {"remediation": st["remediation"]})
    out["balance"] = economy.balance(db, learner.id)
    return out


def move_on(db: Session, learner: Learner, sess: LearnSession, item_id: str) -> None:
    """After at least one wrong attempt the learner may move to the next item (not a skip, no coins)."""
    pend = _pending(learner)
    if pend and pend[1] == item_id and pend[0] in ("practice", "interleave", "warmup") and attempt_no(db, learner.id, item_id) > 1:
        resolve_engagement(db, learner.id, item_id, False, "left_item")
        _set_current(learner, pend[0], None)


def skip(db: Session, learner: Learner, sess: LearnSession, item_id: str, seconds: float) -> dict:
    pend = _pending(learner)
    if not pend or pend[1] != item_id:
        raise economy.SkipNotAllowed("not the current item")
    content = get_content()
    item = content.items[item_id]
    tier = tier_for(db, learner, content, item, pend[0])
    economy.skip(db, learner, item=item, context=pend[0], tier=tier, seconds=seconds)
    resolve_engagement(db, learner.id, item_id, False, "skipped")
    _set_current(learner, pend[0], None)
    return {"balance": economy.balance(db, learner.id)}


def _answer_text(answer: dict) -> str:
    import json
    if "code" in answer:
        return answer["code"]
    if "spec" in answer:
        return answer["spec"]
    return json.dumps({k: v for k, v in answer.items() if k != "learner_pseudo"})


def _int(v):
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _public_verdict(v: dict) -> dict:
    out = dict(v)
    if "judge" in out:
        out["judge"] = {"solo_level": out["judge"].get("solo_level")}
    out.pop("generated_code", None) if False else None
    return out


def progress_view(db: Session, learner: Learner, scr: Screen) -> dict:
    """What the top bar shows while solving: the module's concepts and how far along each one is.
    Monotone-friendly: a concept never shows less than its share of correct answers, and a module only reads 100%
    once its checkpoint is passed."""
    from app.core.config import settings
    content = get_content()
    if not scr.item or scr.item["module"] not in content.module_by_id:
        return {}
    m = content.module_by_id[scr.item["module"]]
    need = settings.advance_streak
    concepts = []
    for tid in m["topic_ids"]:
        tp = adaptive.topic_progress(db, learner.id, tid)
        pct = 100 if tp.advanced else min(90, round(100 * (0.55 * min(tp.correct, need) / need + 0.45 * tp.streak / need)))
        concepts.append({"id": tid, "title": content.topics[tid]["title"], "pct": pct, "done": tp.advanced,
                         "current": tid == scr.item["topic"], "streak": tp.streak})
    count = adaptive.module_practice_count(db, learner.id, content, m["id"])
    passed = adaptive.gate_passed(db, learner.id, m["id"])
    avg = sum(c["pct"] for c in concepts) / max(1, len(concepts))
    module_pct = 100 if passed else min(95, round(0.8 * avg + 15 * min(1, count / max(1, content.item_floor))))
    cur = next((c for c in concepts if c["current"]), None)
    idx = content.module_order.index(m["id"])
    return {"module_title": m["title"], "module_no": idx + 1, "modules": len(content.module_order), "module_pct": module_pct,
            "concepts": concepts, "concept": cur, "done_concepts": sum(1 for c in concepts if c["done"]), "need": need}


def item_for_browser(scr: Screen) -> dict:
    return public_item(scr.item) if scr.item else {}
