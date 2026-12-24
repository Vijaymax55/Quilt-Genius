"""Append-only event writers.

`log_assistance` is the gate every piece of assistance passes through: it writes and FLUSHES the event row
(and its payload) before the caller may render anything. If the write fails, it raises, and the caller must
not show the assistance.
"""
from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import now
from app.core.models import AssistanceEvent, AssistancePayload, Decision, Learner, PetEvent, TelemetryEvent

ASSISTANCE_KINDS = {"worked_example", "faded_steps", "hint_conceptual", "hint_locational", "hint_specific",
                    "question", "llm_chat", "none", "nudge", "direction", "answer_in_words"}
TRIGGERS = {"failure", "request", "gate_pass", "entry_routing", "panel_open"}
SOURCES = {"authored", "llm", "fallback"}

CLIENT_TYPES = {"edit", "run", "first_keystroke", "idle_start", "idle_end", "visibility_hidden", "visibility_visible",
                "panel_open", "panel_close", "docs_open", "worker_timeout", "runner_ready", "item_view",
                "cognitive_load", "pet_hidden", "pet_shown",
                "run_result", "paste", "nudge_shown", "nudge_dismissed", "external_ai"}


class AssistanceLogError(RuntimeError):
    pass


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def log_assistance(db: Session, learner: Learner, *, session_id: int | None, module: str, topic: str, item_id: str,
                   attempt_no: int, tier_before: int, tier_after: int, trigger: str, kind: str, source: str,
                   text: str, learner_text: str | None = None, latency_ms: int = 0,
                   engaged: bool | None = None, evidence: str | None = None) -> AssistanceEvent:
    if kind not in ASSISTANCE_KINDS or trigger not in TRIGGERS or source not in SOURCES:
        raise AssistanceLogError(f"bad assistance event: {kind}/{trigger}/{source}")
    try:
        ev = AssistanceEvent(learner_id=learner.id, arm=learner.arm or "?", session_id=session_id, module=module,
                             topic=topic, item_id=item_id, attempt_no=attempt_no, tier_before=tier_before,
                             tier_after=tier_after, trigger=trigger, assistance_kind=kind, source=source,
                             payload_hash=sha(text), latency_ms=latency_ms, engaged=engaged,
                             engagement_evidence=evidence, resolved_at=now() if engaged is not None else None)
        db.add(ev)
        db.flush()
        db.add(AssistancePayload(event_id=ev.id, text=text, learner_text=learner_text))
        db.flush()
        return ev
    except Exception as e:  # noqa: BLE001
        db.rollback()
        raise AssistanceLogError("assistance event could not be written; assistance withheld") from e


def resolve_engagement(db: Session, learner_id: int, item_id: str, engaged: bool, evidence: str) -> int:
    """Resolve every open assistance event on this item. Returns how many were resolved."""
    rows = db.scalars(select(AssistanceEvent).where(AssistanceEvent.learner_id == learner_id,
                                                    AssistanceEvent.item_id == item_id,
                                                    AssistanceEvent.engaged.is_(None))).all()
    for ev in rows:
        ev.engaged, ev.engagement_evidence, ev.resolved_at = engaged, evidence[:80], now()
    db.flush()
    return len(rows)


def decision(db: Session, learner_id: int, kind: str, inputs: dict, output: dict) -> None:
    db.add(Decision(learner_id=learner_id, kind=kind, inputs_json=inputs, output_json=output))
    db.flush()


def pet_event(db: Session, learner_id: int, state: str, trigger: str) -> None:
    db.add(PetEvent(learner_id=learner_id, state=state, trigger=trigger))


def telemetry(db: Session, learner_id: int, type_: str, payload: dict | None = None, *, session_id=None,
              item_id=None, client_ts=None) -> None:
    db.add(TelemetryEvent(learner_id=learner_id, type=type_, payload_json=payload or {}, session_id=session_id,
                          item_id=item_id, client_ts=client_ts))
