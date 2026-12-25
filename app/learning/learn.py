"""The learning loop: what is on screen, submitting an answer, asking for help, skipping.

Order of service each session: spaced warm-ups -> module gate (when ready) -> comprehension gate (when due) -> practice.
Assistance is only ever produced through `assist`, which logs the event before returning anything.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning import adaptive, economy, fading, policy, spacing
from app.ai import llm, ready
from app.companion import pets
from app.core.content import Content, get_content, public_item
from app.core.db import now
from app.core.events import log_assistance, resolve_engagement, telemetry
from app.learning.grading import grade_item
from app.core.models import AssistanceEvent, AssistancePayload, Attempt, Decision, Draft, Enrolment, GateAttempt, LearnSession, Learner
from app.core.strings import t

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
    ready.forget(learner.id)     # leaving a question clears its prepared help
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


def _make(db, learner, content, item, ctx, intro="") -> Screen:
    mod = content.module_by_id[item["module"]]
    status_count = adaptive.module_practice_count(db, learner.id, content, item["module"])
    d = db.get(Draft, {"learner_id": learner.id, "item_id": item["id"]})
    tier = tier_for(db, learner, content, item, ctx)
    return Screen("item", item=item, context=ctx, tier=tier, intro=intro, module=mod,
                  topic=content.topics[item["topic"]], position=min(status_count + 1, max(content.item_floor, status_count + 1)),
                  floor=content.item_floor, draft=(d.code if d else item.get("starter", "")))


# ---------------------------------------------------------------- assist ---

def served_since(db: Session, learner: Learner, sess: LearnSession, item_id: str):
    """When the question on screen was put there. A question that comes back later starts afresh: help from step 1."""
    for d in db.scalars(select(Decision).where(Decision.learner_id == learner.id, Decision.kind == "next_item")
                        .order_by(Decision.id.desc()).limit(1)):
        if d.output_json.get("item") == item_id:
            return d.created_at
    return sess.started_at


def help_shown(db: Session, learner: Learner, sess: LearnSession, item_id: str) -> int:
    """How many times help has been given on this question since it was served (hints and chat replies alike)."""
    return db.query(AssistanceEvent).filter(AssistanceEvent.learner_id == learner.id, AssistanceEvent.item_id == item_id,
                                            AssistanceEvent.assistance_kind != "none",
                                            AssistanceEvent.created_at >= served_since(db, learner, sess, item_id)).count()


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
    """The next step of help: a nudge, then the direction, then the answer in words. Logged before it is returned."""
    ctx, item = _require_assist(learner, item_id)
    tier = tier_for(db, learner, get_content(), item, ctx)
    pet = learner.pet_name or "Your companion"
    step = fading.step_for(help_shown(db, learner, sess, item_id))
    piece = fading.build(item, step, pet=pet)
    written = ready.take(learner.id, item_id, step)      # written while they were reading; otherwise the authored step
    piece["text"] = written or piece["text"]
    shown = piece["text"] + (("\n" + piece["question"]["ask"]) if piece.get("question") else "")
    ev = log_assistance(db, learner, session_id=sess.id, module=item["module"], topic=item["topic"], item_id=item_id,
                        attempt_no=attempt_no(db, learner.id, item_id), tier_before=tier, tier_after=tier,
                        trigger=trigger, kind=piece["kind"], source="llm" if written else "authored", text=shown)
    return {"event_id": ev.id, "kind": piece["kind"], "step": step, "lead": t(f"help.lead.{step}", pet), "text": piece["text"],
            "question": piece.get("question"), "pet": pet}


def prepare_help(db: Session, learner: Learner, sess: LearnSession, answered: bool = False) -> None:
    """Have the remaining steps written in the background. After a wrong answer they are written again to fit it."""
    pend = _pending(learner)
    item = get_content().items.get(pend[1]) if pend else None
    if not item or pend[0] in NO_ASSIST_CONTEXTS:
        return ready.forget(learner.id)
    seen = None
    if answered:
        last = db.scalar(select(Attempt).where(Attempt.learner_id == learner.id, Attempt.item_id == item["id"]).order_by(Attempt.id.desc()).limit(1))
        seen = {"last_answer": last.answer_text, "last_error": last.stderr} if last else None
    ready.prepare(learner.id, item, fading.step_for(help_shown(db, learner, sess, item["id"])), learner.pet_name or "Your companion", seen)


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
    step = fading.step_for(help_shown(db, learner, sess, item_id))
    if llm.is_stuck_message(message):  # nothing specific was asked: the authored step answers at once
        out = assist(db, learner, sess, item_id)
        return {"event_id": out["event_id"], "text": out["text"], "source": "authored", "step": step, "question": out["question"]}
    ready = fading.build(item, step, pet=pet)["text"]
    import time
    t0 = time.monotonic()
    last = db.scalar(select(Attempt).where(Attempt.learner_id == learner.id, Attempt.item_id == item_id,
                                           Attempt.created_at >= served_since(db, learner, sess, item_id)).order_by(Attempt.id.desc()).limit(1))
    seen = {"learner_code": code, "last_answer": last.answer_text if last else "", "last_error": last.stderr if last else ""}
    out = llm.chat(db, learner, {**item, **seen}, step, message, history, pet, ready)
    if step < 3 and fading.leaks(item, out["text"]):  # the answer is only shared at the third step
        out = {**out, "text": ready, "source": "fallback", "degraded": "answer_withheld"}
    sess.chat_turns += 1
    ev = log_assistance(db, learner, session_id=sess.id, module=item["module"], topic=item["topic"], item_id=item_id,
                        attempt_no=attempt_no(db, learner.id, item_id), tier_before=tier, tier_after=tier, trigger="request",
                        kind="llm_chat", source=out["source"], text=out["text"], learner_text=message[:4000],
                        latency_ms=int((time.monotonic() - t0) * 1000))
    return {"event_id": ev.id, "text": out["text"], "source": out["source"], "step": step, "degraded": out.get("degraded")}


# ---------------------------------------------------------------- submit ---

def submit(db: Session, learner: Learner, sess: LearnSession, item_id: str, answer: dict, tele: dict) -> dict:
    content = get_content()
    pend = _pending(learner)
    if not pend or pend[1] != item_id:
        raise PermissionError("not the current item")
    ctx = pend[0]
    item = content.items[item_id]
    tier = tier_for(db, learner, content, item, ctx)
    since = served_since(db, learner, sess, item_id)
    prior = help_shown(db, learner, sess, item_id)
    hint_taken = prior > 0
    first_answer = not db.scalar(select(Attempt.id).where(Attempt.learner_id == learner.id, Attempt.item_id == item_id,
                                                          Attempt.created_at >= since).limit(1))
    n = attempt_no(db, learner.id, item_id)
    rubric = content.rubrics.get(item.get("rubric") or "", {})
    from app.learning.grading import MarkingUnavailable
    db.commit()     # marking can take a while: don't hold the database meanwhile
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
    if first_answer:
        adaptive.learn_difficulty(db, learner, item, a.id, res.correct and not hint_taken)
    progress = adaptive.topic_progress(db, learner.id, item["topic"])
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
        if ctx == "practice" and progress.advanced and not _passed_before(db, learner.id, item["topic"]):
            spacing.on_topic_advanced(db, learner.id, item["topic"])
            adaptive.decision(db, learner.id, "advance_topic", {"topic": item["topic"], "streak": progress.streak, "solved": progress.solved}, {"advanced": True})
            out["pet"] = pets.react(db, learner, "streak")
            out["events"].append("topic_advanced")
        else:
            out["pet"] = pets.react(db, learner, "correct", variant=a.id)
    else:
        out["pet"] = pets.react(db, learner, "wrong")
        # each miss brings the next step of help, logged as assistance
        if tier is not None:
            try:
                out["help"] = assist(db, learner, sess, item_id, trigger="failure")
            except Exception:  # noqa: BLE001  (assistance withheld if it cannot be logged)
                out["help"] = None
    out["balance"] = economy.balance(db, learner.id)
    db.query(Draft).filter(Draft.learner_id == learner.id, Draft.item_id == item_id).delete() if res.correct else None
    return out


def _passed_before(db: Session, learner_id: int, topic: str) -> bool:
    return any(d.inputs_json.get("topic") == topic for d in db.scalars(
        select(Decision).where(Decision.learner_id == learner_id, Decision.kind == "advance_topic")))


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
    content = get_content()
    if not scr.item or scr.item["module"] not in content.module_by_id:
        return {}
    m = content.module_by_id[scr.item["module"]]
    concepts = []
    for tid in m["topic_ids"]:
        tp = adaptive.topic_progress(db, learner.id, tid)
        concepts.append({"id": tid, "title": content.topics[tid]["title"], "pct": 100 if tp.advanced else min(90, 15 * tp.solved),
                         "done": tp.advanced, "current": tid == scr.item["topic"]})
    count = adaptive.module_practice_count(db, learner.id, content, m["id"])
    passed = adaptive.gate_passed(db, learner.id, m["id"])
    avg = sum(c["pct"] for c in concepts) / max(1, len(concepts))
    module_pct = 100 if passed else min(95, round(0.8 * avg + 15 * min(1, count / max(1, content.item_floor))))
    cur = next((c for c in concepts if c["current"]), None)
    idx = content.module_order.index(m["id"])
    return {"module_title": m["title"], "module_no": idx + 1, "modules": len(content.module_order), "module_pct": module_pct,
            "concepts": concepts, "concept": cur, "done_concepts": sum(1 for c in concepts if c["done"])}


def item_for_browser(scr: Screen) -> dict:
    return public_item(scr.item) if scr.item else {}
