"""Practice orchestration: sessions, concept progression, submissions, help.

Every state change goes through `record()`: store the event, then apply the pure
fading function to it. scripts/replay.py walks the stored events through the same
function; the two must agree row for row.
"""
from __future__ import annotations

import hashlib
import random
import time
from datetime import timedelta
from functools import lru_cache

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import fading, grading, hints, llm
from .config import settings
from .content import get_content
from .db import now
from .events import emit
from .models import (Assessment, Attempt, ChatTurn, ConceptStateRow, Event, Hint, Participant,
                     StudySession)
from .policy import SWITCHES, Rules, load_arm_map, rules_for


# ------------------------------------------------------------------ policy ---

@lru_cache(maxsize=1)
def _arm_map() -> dict:
    return load_arm_map(settings.arm_map_path)


def rules_of(p: Participant) -> Rules | None:
    if not p.arm_code:
        return None
    try:
        return rules_for(_arm_map()[p.arm_code])
    except (FileNotFoundError, KeyError):
        return None


# ---------------------------------------------------------------- sessions ---

def active_assessment(db: Session, p: Participant) -> Assessment | None:
    return db.scalar(select(Assessment).where(Assessment.participant_id == p.id,
                                              Assessment.submitted_at.is_(None),
                                              Assessment.deadline_at > now()))


def current_session(db: Session, p: Participant) -> StudySession:
    last = db.scalar(select(StudySession).where(StudySession.participant_id == p.id)
                     .order_by(StudySession.ordinal.desc()))
    t = now()
    if last and last.ended_at and t - last.ended_at < timedelta(minutes=settings.session_gap_minutes):
        return last
    if last and last.ended_at is None and t - last.started_at < timedelta(minutes=settings.session_gap_minutes):
        return last
    if last:
        emit(db, p.id, "session_end", {"active_seconds": last.active_seconds}, session_id=last.id)
    s = StudySession(participant_id=p.id, ordinal=(last.ordinal + 1) if last else 1, started_at=t)
    db.add(s)
    db.flush()
    emit(db, p.id, "session_start", {"content_hash": get_content().hash, "switches": SWITCHES}, session_id=s.id)
    return s


def touch_session(s: StudySession) -> None:
    t = now()
    last = s.ended_at or s.started_at
    s.active_seconds = (s.active_seconds or 0) + min(max((t - last).total_seconds(), 0), 120)
    s.ended_at = t


# ----------------------------------------------------------------- fading ---

def to_state(row: ConceptStateRow) -> fading.ConceptState:
    return fading.ConceptState(u=row.u, s=row.s, solved=row.solved, consecutive_fails=row.consecutive_fails,
                               current_problem_id=row.current_problem_id, mercy_open_for=row.mercy_open_for,
                               assisted=frozenset(row.assisted_json or []), gate_open=row.gate_opened_at is not None,
                               gate_forced=row.gate_forced)


def _store(row: ConceptStateRow, st: fading.ConceptState, rules: Rules) -> None:
    row.u, row.s, row.solved = st.u, st.s, st.solved
    row.consecutive_fails, row.current_problem_id, row.mercy_open_for = st.consecutive_fails, st.current_problem_id, st.mercy_open_for
    row.assisted_json = sorted(st.assisted)
    row.max_level = fading.max_level(st, rules)
    row.gate_forced = st.gate_forced


def record(db: Session, p: Participant, sess: StudySession, rules: Rules, row: ConceptStateRow,
           etype: str, problem_id: str | None, payload: dict | None = None,
           payload_fn=None) -> fading.ConceptState:
    """Store one event; if it is a fading input, apply the pure function and emit derived events."""
    before = to_state(row)
    after = fading.apply(before, etype, problem_id, rules)
    payload = dict(payload or {})
    if payload_fn:
        payload.update(payload_fn(after))
    emit(db, p.id, etype, payload, session_id=sess.id, problem_id=problem_id)
    if etype not in fading.INPUT_EVENTS:
        return before
    if after.mercy_open_for and after.mercy_open_for != before.mercy_open_for:
        emit(db, p.id, "mercy_fired", {"levels": fading.levels_available(after, rules)},
             session_id=sess.id, problem_id=problem_id)
    old_max, new_max = fading.max_level(before, rules), fading.max_level(after, rules)
    for lv in range(old_max, new_max, -1):
        emit(db, p.id, "level_closed", {"level": lv, "u": after.u}, session_id=sess.id, problem_id=problem_id)
    if after.gate_open and not before.gate_open:
        row.gate_opened_at = now()
        emit(db, p.id, "gate_opened", {"u": after.u, "s": after.s, "solved": after.solved},
             session_id=sess.id, problem_id=problem_id)
        emit(db, p.id, "concept_complete", {"concept": row.concept_id, "forced": False}, session_id=sess.id)
    _store(row, after, rules)
    return after


# ------------------------------------------------------- concept & problem ---

def problem_order(p: Participant, concept: dict) -> list[str]:
    """Random order per participant, reproducible from the participant code. Pool = first N."""
    seed = int(hashlib.sha256(f"{p.code}:{concept['slug']}".encode()).hexdigest(), 16)
    ids = list(concept["problem_ids"])
    random.Random(seed).shuffle(ids)
    return ids[: max(SWITCHES["problems_per_concept"], 1)]


def concept_rows(db: Session, p: Participant) -> dict[str, ConceptStateRow]:
    return {r.concept_id: r for r in db.scalars(select(ConceptStateRow).where(ConceptStateRow.participant_id == p.id))}


def current_concept(db: Session, p: Participant, sess: StudySession):
    rows = concept_rows(db, p)
    for c in get_content().concepts:
        row = rows.get(c["slug"])
        if row and (row.gate_opened_at or row.gate_forced):
            continue
        if row is None:
            rules = rules_of(p)
            row = ConceptStateRow(participant_id=p.id, concept_id=c["slug"], assisted_json=[],
                                  max_level=fading.max_level(fading.ConceptState(), rules), started_at=now())
            db.add(row)
            db.flush()
            emit(db, p.id, "concept_start", {"concept": c["slug"], "gate_rule": SWITCHES["gate_rule"],
                                             "l1_floor": SWITCHES["l1_floor"],
                                             "pool": problem_order(p, c)}, session_id=sess.id)
        return c, row
    return None, None


def solved_ids(db: Session, p: Participant, concept_slug: str) -> set[str]:
    return set(db.scalars(select(Attempt.problem_id).where(Attempt.participant_id == p.id,
                                                           Attempt.concept_id == concept_slug,
                                                           Attempt.passed.is_(True))))


def open_problem(db: Session, p: Participant, sess: StudySession):
    """Resolve and open the learner's current problem. Returns (concept, row, problem, attempt, levels)
    or (None, ...) when every concept is complete. Handles pool exhaustion."""
    rules = rules_of(p)
    while True:
        concept, row = current_concept(db, p, sess)
        if concept is None:
            return None, None, None, None, []
        done = solved_ids(db, p, concept["slug"])
        order = problem_order(p, concept)
        pid = row.current_problem_id if row.current_problem_id and row.current_problem_id not in done else None
        pid = pid or next((x for x in order if x not in done), None)
        if pid is None:  # pool exhausted without the gate opening: advance, never loop back
            record(db, p, sess, rules, row, "gate_forced", None, {"concept": concept["slug"]})
            emit(db, p.id, "concept_complete", {"concept": concept["slug"], "forced": True}, session_id=sess.id)
            continue
        att = db.scalar(select(Attempt).where(Attempt.participant_id == p.id, Attempt.problem_id == pid))
        if att is None:
            problem = get_content().problems[pid]
            att = Attempt(participant_id=p.id, problem_id=pid, concept_id=concept["slug"], session_id=sess.id,
                          opened_at=now(), draft_code=problem.get("starter", ""),
                          tests_total=len(problem["tests"]))
            db.add(att)
            db.flush()
        st = record(db, p, sess, rules, row, "problem_open", pid,
                    payload_fn=lambda s: {"levels_offered": fading.levels_available(s, rules)})
        return concept, row, get_content().problems[pid], att, fading.levels_available(st, rules)


# ---------------------------------------------------------------- actions ---

def _current(db: Session, p: Participant, sess: StudySession):
    rules = rules_of(p)
    if rules is None:
        raise HTTPException(409, "not_ready")
    if active_assessment(db, p):
        raise HTTPException(403, "assessment_in_progress")
    from .assess.routes import practice_closed
    if practice_closed(db, p):
        raise HTTPException(403, "practice_closed")
    concept, row = current_concept(db, p, sess)
    if concept is None or not row.current_problem_id:
        raise HTTPException(409, "no_open_problem")
    att = db.scalar(select(Attempt).where(Attempt.participant_id == p.id, Attempt.problem_id == row.current_problem_id))
    return rules, concept, row, get_content().problems[row.current_problem_id], att


def submit(db: Session, p: Participant, sess: StudySession, code: str) -> dict:
    rules, concept, row, problem, att = _current(db, p, sess)
    g = grading.grade(code, problem["tests"])
    att.submit_count += 1
    att.code_text, att.draft_code, att.submitted_at = code, code, now()
    att.tests_passed, att.tests_total = g.passed, g.total
    att.error_class = None if g.all_passed else g.error_class
    emit(db, p.id, "submit", {"code": code, "passed": g.passed, "total": g.total, "error_class": att.error_class},
         session_id=sess.id, problem_id=problem["id"])
    if g.all_passed:
        st = record(db, p, sess, rules, row, "pass", problem["id"])
        att.passed = True
        att.assisted = fading.is_assisted(st, problem["id"]) or att.mercy_used
        if not st.gate_open and not (set(problem_order(p, concept)) - solved_ids(db, p, concept["slug"]) - {problem["id"]}):
            db.flush()
            open_problem(db, p, sess)  # records gate_forced and moves on
    else:
        st = record(db, p, sess, rules, row, "fail", problem["id"], {"error_class": g.error_class})
        if st.mercy_open_for == problem["id"]:
            att.mercy_used = True
    return {"passed": g.passed, "total": g.total, "all_passed": g.all_passed, "results": g.results,
            "meter": fading.meter(st), "levels": fading.levels_available(st, rules) if not g.all_passed else [],
            "gate_open": st.gate_open, "concept": concept["display_name"], "concept_icon": concept["icon"],
            "assisted": bool(g.all_passed and att.assisted),
            "next_concept": (get_content().concept_after(concept["slug"]) or {}).get("display_name")}


def request_hint(db: Session, p: Participant, sess: StudySession, level: int, code: str,
                 self_explanation: str | None, dwell_ms: int | None) -> dict:
    rules, concept, row, problem, att = _current(db, p, sess)
    st = to_state(row)
    if rules.channel != "ladder" or level not in fading.levels_available(st, rules):
        raise HTTPException(403, "level_not_available")
    if level == 4 and len((self_explanation or "").strip()) < 10:
        raise HTTPException(422, "self_explanation_required")
    att.draft_code = code
    record(db, p, sess, rules, row, "hint_request", problem["id"], {"level": level, "dwell_ms": dwell_ms})
    if level == 4:
        emit(db, p.id, "self_explanation_submitted", {"text": self_explanation}, session_id=sess.id, problem_id=problem["id"])
    meta = {"source": "reviewed", "filter_triggered": False, "regenerated": False, "downgraded_to": None, "provider_failed": False}
    if level == 3:
        g = grading.grade(code, problem["tests"])
        failing = next((r for r in g.results if not r["passed"]), None)
        meta = hints.serve_l3(db, participant=p, session_id=sess.id, problem=problem, code=code, failing=failing)
        body = {"text": meta.pop("text")}
    elif level == 4:
        l4 = hints.reviewed(problem, 4)
        body = {"example_problem": l4["problem"], "example_solution": l4["solution"], "explanation": l4["explanation"]}
    else:
        body = {"text": hints.reviewed(problem, level)}
    served = meta["downgraded_to"] or level
    digest = hints.sha(repr(sorted(body.items())))
    db.add(Hint(attempt_id=att.id, level=level, source=meta["source"], dwell_ms=dwell_ms,
                filter_triggered=meta["filter_triggered"], regenerated=meta["regenerated"],
                downgraded_to=meta["downgraded_to"], provider_failed=meta["provider_failed"],
                self_explanation_text=self_explanation if level == 4 else None, body_hash=digest))
    emit(db, p.id, "hint_shown", {"level": level, "served_level": served, "source": meta["source"], "body_hash": digest},
         session_id=sess.id, problem_id=problem["id"])
    # The learner is never told about a downgrade: the panel shows the text under the level they chose.
    return {"level": level, **body}


def l4_preview(db: Session, p: Participant, sess: StudySession) -> dict:
    """The example's problem statement and the self-explanation prompt (no solution, no state change)."""
    rules, concept, row, problem, att = _current(db, p, sess)
    if rules.channel != "ladder" or 4 not in fading.levels_available(to_state(row), rules):
        raise HTTPException(403, "level_not_available")
    l4 = hints.reviewed(problem, 4)
    return {"example_problem": l4["problem"], "prompt": l4.get("prompt", "In a sentence: how is this example like your problem?")}


def chat(db: Session, p: Participant, sess: StudySession, message: str, code: str) -> dict:
    rules, concept, row, problem, att = _current(db, p, sess)
    if rules.channel != "chat":
        raise HTTPException(403, "not_available")
    message = message.strip()[:4000]
    if not message:
        raise HTTPException(422, "empty")
    att.draft_code = code
    history = [{"role": t.role, "content": t.content} for t in
               db.scalars(select(ChatTurn).where(ChatTurn.attempt_id == att.id).order_by(ChatTurn.id))][-20:]
    record(db, p, sess, rules, row, "chat_prompt", problem["id"], {"text": message})
    db.add(ChatTurn(attempt_id=att.id, role="user", content=message, token_count=0))
    t0 = time.perf_counter()
    try:
        reply, tokens = llm.get_provider().generate("chat", problem, code, history=history, message=message)
        llm.log_call(p.code, "chat", problem["id"], message, reply, True, (time.perf_counter() - t0) * 1000)
    except llm.ProviderError as e:
        llm.log_call(p.code, "chat", problem["id"], message, None, False, (time.perf_counter() - t0) * 1000)
        emit(db, p.id, "provider_failed", {"level": "chat", "reason": str(e)[:300]}, session_id=sess.id, problem_id=problem["id"])
        reply, tokens = "The assistant isn't answering just now. Your code is saved; try again in a moment.", 0
    db.add(ChatTurn(attempt_id=att.id, role="assistant", content=reply, token_count=tokens))
    emit(db, p.id, "chat_response", {"text": reply, "tokens": tokens}, session_id=sess.id, problem_id=problem["id"])
    return {"reply": reply}


def session_summary(db: Session, p: Participant, sess: StudySession) -> dict:
    rows = db.execute(select(Event.problem_id).where(Event.session_id == sess.id, Event.type == "pass")).all()
    pids = [r[0] for r in rows]
    unaided = 0
    if pids:
        unaided = sum(1 for a in db.scalars(select(Attempt).where(Attempt.participant_id == p.id, Attempt.problem_id.in_(pids)))
                      if not a.assisted)
    return {"solved": len(pids), "unaided": unaided}


def journey(db: Session, p: Participant) -> dict:
    """Everything the journey screen shows: named levels, a node per concept, and totals.
    Visible progression only (spec §10): no points, streaks or badges. Identical in every arm."""
    content = get_content()
    rows = concept_rows(db, p)
    passed = db.scalars(select(Attempt).where(Attempt.participant_id == p.id, Attempt.passed.is_(True))).all()
    by_concept: dict[str, list[Attempt]] = {}
    for a in passed:
        by_concept.setdefault(a.concept_id, []).append(a)
    nodes, current_seen = [], False
    for c in content.concepts:
        row = rows.get(c["slug"])
        st = to_state(row) if row else fading.ConceptState()
        complete = bool(row and (row.gate_opened_at or row.gate_forced))
        current = not complete and not current_seen
        current_seen = current_seen or current
        solved = by_concept.get(c["slug"], [])
        nodes.append({"slug": c["slug"], "name": c["display_name"], "icon": c["icon"], "level_index": c["level_index"],
                      "meter": fading.meter(st), "complete": complete, "current": current, "started": row is not None,
                      "solved": len(solved), "unaided": sum(1 for a in solved if not a.assisted)})
    levels = []
    for i, lv in enumerate(content.levels, 1):
        members = [n for n in nodes if n["level_index"] == i]
        levels.append({"index": i, "name": lv["name"], "tagline": lv["tagline"], "nodes": members,
                       "complete": sum(1 for n in members if n["complete"]), "total": len(members)})
    done = sum(1 for n in nodes if n["complete"])
    current = next((n for n in nodes if n["current"]), None)
    return {"levels": levels, "nodes": nodes, "current": current,
            "current_level": next((lv for lv in levels if current and current in lv["nodes"]), None),
            "totals": {"complete": done, "concepts": len(nodes), "solved": len(passed),
                       "unaided": sum(1 for a in passed if not a.assisted),
                       "pct": round(100 * done / max(len(nodes), 1))}}


def problem_number(db: Session, p: Participant, concept_slug: str) -> int:
    """1-based position of the current problem within its concept (problems opened so far)."""
    return len(db.scalars(select(Attempt.id).where(Attempt.participant_id == p.id, Attempt.concept_id == concept_slug)).all())
