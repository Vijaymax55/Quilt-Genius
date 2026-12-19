"""Append-only event emitter. Server-stamped; client timestamps are stored, never used for ordering."""
from __future__ import annotations

from sqlalchemy.orm import Session

from .models import Event

# Telemetry the browser may report. Everything that moves u, s or availability
# (pass, fail, hint_request, mercy_fired, gate_*, ...) is server-only and is
# rejected if a client tries to send it.
CLIENT_TYPES = {
    "edit", "run", "test_result", "idle_start", "idle_end", "salience_cue",
    "hint_confirm_shown", "hint_confirm_declined", "paste", "window_blur", "window_focus",
    "docs_open", "help_panel_open", "help_panel_close", "session_soft_boundary",
    "worker_timeout", "runner_ready",
    # assessment page
    "item_view", "item_skip", "fullscreen_enter", "fullscreen_exit",
}

SERVER_TYPES = {
    "session_start", "session_end", "concept_start", "concept_complete", "problem_open",
    "submit", "pass", "fail", "hint_request", "hint_shown", "self_explanation_submitted",
    "mercy_fired", "level_closed", "gate_opened", "gate_forced", "chat_prompt", "chat_response",
    "provider_failed", "filter_triggered", "consent", "assessment_start", "assessment_submit",
    "calibration", "external_use",
}


def emit(db: Session, participant_id: int, type_: str, payload: dict | None = None, *,
         session_id: int | None = None, problem_id: str | None = None,
         client_ts: float | None = None) -> Event:
    ev = Event(participant_id=participant_id, type=type_, payload_json=payload or {},
               session_id=session_id, problem_id=problem_id, client_ts=client_ts)
    db.add(ev)
    db.flush()  # assign the monotone id now; ordering is by id
    return ev
