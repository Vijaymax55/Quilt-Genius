"""Quilt v2 data model. Every column's `comment` is its codebook entry (scripts/export.py builds the
data dictionary from them).

Research tables are APPEND-ONLY: the ORM refuses UPDATE and DELETE on them. The one sanctioned exception
is AssistanceEvent.engaged / engagement_evidence / resolved_at, which are written once when take-up is resolved.
Operational tables (Learner profile, Draft, LearnSession, Enrolment, AssessmentSession) are mutable.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, event, inspect
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, now


def col(type_, comment, *args, **kw):
    return mapped_column(type_, *args, comment=comment, **kw)


def _id():
    return col(Integer, "Row id", primary_key=True)


def _learner():
    return col(Integer, "Learner", ForeignKey("learners.id"), index=True)


def _created():
    return col(DateTime, "Server time (UTC)", default=now)


# ----------------------------------------------------------------- operational ---

class Learner(Base):
    __tablename__ = "learners"
    id: Mapped[int] = _id()
    pseudo_id: Mapped[str] = col(String(36), "Pseudonymous id; the only identifier sent to the LLM API or exported", unique=True, index=True)
    email: Mapped[str] = col(String(254), "Login email (exported only in learner_contact.csv)", unique=True, index=True)
    first_name: Mapped[str | None] = col(String(60), "First name (exported only in learner_contact.csv)", nullable=True)
    last_name: Mapped[str | None] = col(String(60), "Last name (exported only in learner_contact.csv)", nullable=True)
    avatar: Mapped[str] = col(String(10), "Profile picture choice: m | f (built-in) | upload", default="m")
    research_choice: Mapped[str | None] = col(String(10), "Answer to the optional research invitation: joined | declined | left; null = not asked yet", nullable=True)
    password_hash: Mapped[str] = col(String(255), "Argon2 hash (never exported)")
    arm: Mapped[str | None] = col(String(1), "Trial arm A (constant tier 3) | B (adaptive fading) | C (external benchmark)", nullable=True)
    stratum: Mapped[str | None] = col(String(40), "Randomisation stratum: prior programming exposure x prior AI-tool use", nullable=True)
    consent_version: Mapped[str | None] = col(String(10), "Consent version agreed", nullable=True)
    onboarding_step: Mapped[int] = col(Integer, "Next onboarding step 1-6; 7 = done", default=1)
    profile_json: Mapped[dict] = col(JSON, "Participant profile answers (role, sector, experience, exposure, AI use, hours)", default=dict)
    pet_species: Mapped[str | None] = col(String(20), "Companion species", nullable=True)
    pet_name: Mapped[str | None] = col(String(20), "Companion name", nullable=True)
    pet_renamed: Mapped[bool] = col(Boolean, "The one permitted rename has been used", default=False)
    profile_image: Mapped[str | None] = col(String(120), "Uploaded profile picture path (never exported)", nullable=True)
    entry_module: Mapped[str | None] = col(String(8), "Starting module from pre-test routing", nullable=True)
    current_item_id: Mapped[str | None] = col(String(80), "Item on screen, for exact resume", nullable=True)
    last_active_at: Mapped[datetime | None] = col(DateTime, "Last activity (UTC)", nullable=True)
    withdrawn_at: Mapped[datetime | None] = col(DateTime, "Withdrawal (UTC): excluded from analysis, audit trail kept", nullable=True)
    is_admin: Mapped[bool] = col(Boolean, "Research team account", default=False)
    created_at: Mapped[datetime] = _created()


class PasswordReset(Base):
    __tablename__ = "password_resets"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    token_hash: Mapped[str] = col(String(64), "sha256 of the emailed one-time code (salted with learner id)", index=True)
    attempts: Mapped[int] = col(Integer, "Wrong codes entered", default=0)
    expires_at: Mapped[datetime] = col(DateTime, "Expiry (UTC)")
    used_at: Mapped[datetime | None] = col(DateTime, "When used", nullable=True)


class Enrolment(Base):
    __tablename__ = "enrolments"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = col(Integer, "Learner", ForeignKey("learners.id"), unique=True)
    started_at: Mapped[datetime] = col(DateTime, "Programme start: first question served (UTC)", default=now)
    programme_ended_at: Mapped[datetime | None] = col(DateTime, "Post-test completed (UTC)", nullable=True)
    delayed_due_at: Mapped[datetime | None] = col(DateTime, "Delayed transfer test due (UTC)", nullable=True)
    delayed_invited_at: Mapped[datetime | None] = col(DateTime, "Delayed-test invitation sent", nullable=True)
    last_reminder_at: Mapped[datetime | None] = col(DateTime, "Last re-engagement email", nullable=True)


class LearnSession(Base):
    __tablename__ = "learn_sessions"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    started_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime] = col(DateTime, "Last activity in the session", default=now)
    warmup_ids: Mapped[list] = col(JSON, "Spaced warm-up items queued for this session", default=list)
    chat_turns: Mapped[int] = col(Integer, "Conversational turns used this session", default=0)


class Draft(Base):
    __tablename__ = "drafts"
    learner_id: Mapped[int] = col(Integer, "Learner", ForeignKey("learners.id"), primary_key=True)
    item_id: Mapped[str] = col(String(80), "Item", primary_key=True)
    code: Mapped[str] = col(Text, "Autosaved draft", default="")
    updated_at: Mapped[datetime] = col(DateTime, "UTC", default=now, onupdate=now)


class AssessmentSession(Base):
    __tablename__ = "assessment_sessions"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    kind: Mapped[str] = col(String(24), "pretest | post_assisted | post_unassisted | delayed")
    form: Mapped[str] = col(String(8), "Parallel form served")
    position: Mapped[int] = col(Integer, "Index of the next item", default=0)
    started_at: Mapped[datetime] = _created()
    submitted_at: Mapped[datetime | None] = col(DateTime, "Completed (UTC)", nullable=True)
    score: Mapped[float | None] = col(Float, "Proportion correct", nullable=True)


class EmailOutbox(Base):
    __tablename__ = "email_outbox"
    id: Mapped[int] = _id()
    learner_id: Mapped[int | None] = col(Integer, "Learner", nullable=True)
    kind: Mapped[str] = col(String(30), "password_reset | reengage | delayed_invite | delayed_reminder")
    to_addr: Mapped[str] = col(String(254), "Recipient (never exported)")
    subject: Mapped[str] = col(String(200), "Subject")
    body: Mapped[str] = col(Text, "Body")
    created_at: Mapped[datetime] = _created()
    sent_at: Mapped[datetime | None] = col(DateTime, "Delivered (UTC)", nullable=True)


class JudgeCache(Base):
    __tablename__ = "judge_cache"
    cache_key: Mapped[str] = col(String(64), "sha256(item_id, rubric_version, prompt_version, normalised text)", primary_key=True)
    response_json: Mapped[dict] = col(JSON, "Judged result {solo_level, justification, confidence}")
    model: Mapped[str] = col(String(60), "Resolved model string")
    created_at: Mapped[datetime] = _created()


# ----------------------------------------------------------- research (append-only) ---

class ContentVersion(Base):
    __tablename__ = "content_versions"
    hash: Mapped[str] = col(String(64), "sha256 of the content tree", primary_key=True)
    summary_json: Mapped[dict] = col(JSON, "Module/topic/item counts at this version", default=dict)
    created_at: Mapped[datetime] = _created()


class Consent(Base):
    __tablename__ = "consents"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    version: Mapped[str] = col(String(10), "Consent version")
    action: Mapped[str] = col(String(12), "agree | leave (left the study, account kept) | withdraw (account closed)")
    ip: Mapped[str] = col(String(64), "Client IP at the time (never exported)")
    created_at: Mapped[datetime] = _created()


class Attempt(Base):
    __tablename__ = "item_attempts"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    session_id: Mapped[int | None] = col(Integer, "Learning session", nullable=True)
    assessment_id: Mapped[int | None] = col(Integer, "Assessment session, for assessment items", nullable=True)
    module: Mapped[str] = col(String(8), "Module id, e.g. M1")
    topic: Mapped[str] = col(String(40), "Topic id")
    item_id: Mapped[str] = col(String(80), "Item id", index=True)
    item_type: Mapped[str] = col(String(20), "predict_output | trace_state | explain_plain | find_defect | fix_defect | write_code | choose_shape | write_spec | review_generated")
    context: Mapped[str] = col(String(24), "practice | warmup | interleave | gate | comprehension | pretest | post_assisted | post_unassisted | delayed")
    attempt_no: Mapped[int] = col(Integer, "1-based attempt number for this learner and item")
    tier: Mapped[int | None] = col(Integer, "Assistance tier in force (null where assistance is disabled)", nullable=True)
    correct: Mapped[bool] = col(Boolean, "Graded correct")
    score: Mapped[float] = col(Float, "Score 0-1")
    hint_taken: Mapped[bool] = col(Boolean, "Any help was shown since the question was last served, before this attempt", default=False)
    answer_text: Mapped[str] = col(Text, "Submitted source or answer")
    verdict_json: Mapped[dict] = col(JSON, "Grader output (per-test results, judge result)", default=dict)
    stdout: Mapped[str] = col(Text, "Captured stdout", default="")
    stderr: Mapped[str] = col(Text, "Captured error / traceback", default="")
    runtime_ms: Mapped[int | None] = col(Integer, "Server grading time", nullable=True)
    content_version: Mapped[str] = col(String(64), "Content version hash at the time of the attempt")
    first_keystroke_ms: Mapped[int | None] = col(Integer, "Render to first keystroke (client)", nullable=True)
    edit_count: Mapped[int | None] = col(Integer, "Edit events before submit", nullable=True)
    runs_before_submit: Mapped[int | None] = col(Integer, "Local runs before submit", nullable=True)
    active_ms: Mapped[int | None] = col(Integer, "Honest time on task: visible and not idle > 90 s", nullable=True)
    idle_ms: Mapped[int | None] = col(Integer, "Time excluded as idle or hidden", nullable=True)
    paste_count: Mapped[int | None] = col(Integer, "Paste events on this item", nullable=True)
    created_at: Mapped[datetime] = _created()


class Skip(Base):
    __tablename__ = "skips"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    module: Mapped[str] = col(String(8), "Module")
    topic: Mapped[str] = col(String(40), "Topic")
    item_id: Mapped[str] = col(String(80), "Item skipped")
    tier: Mapped[int | None] = col(Integer, "Tier in force", nullable=True)
    coin_balance_before: Mapped[int] = col(Integer, "Coin balance before the skip")
    seconds_before_skip: Mapped[float] = col(Float, "Seconds on the item before skipping")
    created_at: Mapped[datetime] = _created()


class CoinLedger(Base):
    __tablename__ = "coin_ledger"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    delta: Mapped[int] = col(Integer, "Coins added (+) or spent (-)")
    reason: Mapped[str] = col(String(30), "correct_first | correct_after_hint | warmup | module_complete | skip")
    item_id: Mapped[str | None] = col(String(80), "Item", nullable=True)
    created_at: Mapped[datetime] = _created()


class AssistanceEvent(Base):
    __tablename__ = "assistance_events"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    arm: Mapped[str] = col(String(1), "Arm")
    session_id: Mapped[int | None] = col(Integer, "Learning session", nullable=True)
    module: Mapped[str] = col(String(8), "Module")
    topic: Mapped[str] = col(String(40), "Topic")
    item_id: Mapped[str] = col(String(80), "Item")
    attempt_no: Mapped[int] = col(Integer, "Attempt number the assistance preceded")
    tier_before: Mapped[int] = col(Integer, "Tier before")
    tier_after: Mapped[int] = col(Integer, "Tier after")
    trigger: Mapped[str] = col(String(20), "failure | request | gate_pass | entry_routing | panel_open")
    assistance_kind: Mapped[str] = col(String(20), "nudge | direction | answer_in_words | llm_chat (before 2026-12-25 also: worked_example | faded_steps | hint_* | question | none)")
    source: Mapped[str] = col(String(10), "authored | llm | fallback")
    payload_hash: Mapped[str] = col(String(64), "sha256 of what was shown")
    engaged: Mapped[bool | None] = col(Boolean, "Learner engaged (answered, corrected, passed explanation); null until resolved", nullable=True)
    engagement_evidence: Mapped[str | None] = col(String(80), "What resolved engaged", nullable=True)
    resolved_at: Mapped[datetime | None] = col(DateTime, "When engaged was resolved", nullable=True)
    latency_ms: Mapped[int] = col(Integer, "Time to produce the assistance", default=0)
    created_at: Mapped[datetime] = _created()


class AssistancePayload(Base):
    __tablename__ = "assistance_payloads"
    event_id: Mapped[int] = col(Integer, "Assistance event", ForeignKey("assistance_events.id"), primary_key=True)
    learner_text: Mapped[str | None] = col(Text, "Learner message that prompted it (chat)", nullable=True)
    text: Mapped[str] = col(Text, "Full text shown")


class TierTransition(Base):
    __tablename__ = "tier_transitions"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    topic: Mapped[str] = col(String(40), "Topic", index=True)
    tier_before: Mapped[int | None] = col(Integer, "Tier before (null at entry)", nullable=True)
    tier_after: Mapped[int] = col(Integer, "Tier after")
    trigger: Mapped[str] = col(String(30), "entry_routing | failed_decision | take_up")
    evidence: Mapped[str] = col(String(120), "What caused it")
    created_at: Mapped[datetime] = _created()


class GateAttempt(Base):
    __tablename__ = "gate_attempts"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    module: Mapped[str] = col(String(8), "Module gated")
    gate_kind: Mapped[str] = col(String(16), "module | comprehension")
    topic: Mapped[str | None] = col(String(40), "Topic (comprehension gates)", nullable=True)
    item_id: Mapped[str] = col(String(80), "Gate item")
    attempt_id: Mapped[int] = col(Integer, "Attempt row")
    passed: Mapped[bool] = col(Boolean, "Passed")
    created_at: Mapped[datetime] = _created()


class PasteEvent(Base):
    __tablename__ = "paste_events"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    item_id: Mapped[str] = col(String(80), "Item")
    chars: Mapped[int] = col(Integer, "Characters pasted")
    source: Mapped[str] = col(String(10), "in_app (copied from this page) | external")
    passes_tests: Mapped[bool | None] = col(Boolean, "Pasted text alone passes the item's tests (code items)", nullable=True)
    created_at: Mapped[datetime] = _created()


class MasteryEstimate(Base):
    __tablename__ = "mastery_estimates"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    topic: Mapped[str] = col(String(40), "Topic", index=True)
    value: Mapped[float] = col(Float, "EMA mastery estimate 0-1 after this update")
    attempt_id: Mapped[int | None] = col(Integer, "Attempt that caused it", nullable=True)
    estimator: Mapped[str] = col(String(20), "Estimator id", default="ema_v1")
    created_at: Mapped[datetime] = _created()


class DifficultyUpdate(Base):
    __tablename__ = "difficulty_updates"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    item_id: Mapped[str] = col(String(80), "Question", index=True)
    attempt_id: Mapped[int] = col(Integer, "Attempt that caused it")
    solved_alone: Mapped[bool] = col(Boolean, "Right on the first try with no help")
    expected: Mapped[float] = col(Float, "Predicted chance of that, 0-1, before the answer")
    ability: Mapped[float] = col(Float, "Learner ability after the answer (logits)")
    difficulty: Mapped[float] = col(Float, "Question difficulty after the answer (logits)")
    answers_counted: Mapped[int] = col(Integer, "Answers behind this question's difficulty so far (test accounts do not count)")
    created_at: Mapped[datetime] = _created()


class SpacingReview(Base):
    __tablename__ = "spacing_reviews"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    topic: Mapped[str] = col(String(40), "Topic", index=True)
    interval_index: Mapped[int] = col(Integer, "Index into the interval ladder 3/7/16/35 days")
    due_at: Mapped[datetime] = col(DateTime, "Next review due (UTC)")
    result: Mapped[str] = col(String(12), "scheduled | passed | failed")
    item_id: Mapped[str | None] = col(String(80), "Warm-up item reviewed", nullable=True)
    created_at: Mapped[datetime] = _created()


class Decision(Base):
    __tablename__ = "adaptive_decisions"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    kind: Mapped[str] = col(String(30), "entry_routing | topic_level | next_item | advance_topic | gate_ready | gate_fail_remediate | module_unlock")
    inputs_json: Mapped[dict] = col(JSON, "Inputs to the decision", default=dict)
    output_json: Mapped[dict] = col(JSON, "Decision", default=dict)
    created_at: Mapped[datetime] = _created()


class PetEvent(Base):
    __tablename__ = "pet_events"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    state: Mapped[str] = col(String(12), "idle | thinking | pleased | concerned | proud | resting")
    trigger: Mapped[str] = col(String(30), "Pedagogical event that caused it")
    created_at: Mapped[datetime] = _created()


class InstrumentResponse(Base):
    __tablename__ = "instrument_responses"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    instrument: Mapped[str] = col(String(40), "Instrument id")
    wave: Mapped[str] = col(String(16), "baseline | end | task")
    item_key: Mapped[str] = col(String(60), "Item key")
    value: Mapped[float] = col(Float, "Response value")
    created_at: Mapped[datetime] = _created()


class JudgedResponse(Base):
    __tablename__ = "judged_responses"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    item_id: Mapped[str] = col(String(80), "Item")
    field: Mapped[str] = col(String(20), "explanation | reason | justification")
    raw_text: Mapped[str] = col(Text, "Learner text judged")
    model: Mapped[str] = col(String(60), "Resolved model string")
    prompt_version: Mapped[str] = col(String(20), "Judge prompt version")
    rubric_version: Mapped[str] = col(String(20), "Rubric version")
    solo_level: Mapped[str] = col(String(20), "prestructural | unistructural | multistructural | relational")
    justification: Mapped[str] = col(Text, "Judge justification")
    confidence: Mapped[float] = col(Float, "Judge confidence 0-1")
    raw_response: Mapped[str] = col(Text, "Full raw response")
    latency_ms: Mapped[int] = col(Integer, "Latency")
    prompt_tokens: Mapped[int] = col(Integer, "Prompt tokens", default=0)
    completion_tokens: Mapped[int] = col(Integer, "Completion tokens", default=0)
    cache_key: Mapped[str] = col(String(64), "Judge cache key")
    cached: Mapped[bool] = col(Boolean, "Served from cache", default=False)
    created_at: Mapped[datetime] = _created()


class LLMCall(Base):
    __tablename__ = "llm_calls"
    id: Mapped[int] = _id()
    learner_id: Mapped[int | None] = col(Integer, "Learner", nullable=True, index=True)
    purpose: Mapped[str] = col(String(16), "judge | chat | write_spec | prepare (help written ahead of time)")
    model: Mapped[str] = col(String(60), "Resolved model string")
    ok: Mapped[bool] = col(Boolean, "Call succeeded")
    degraded: Mapped[str | None] = col(String(40), "Why we fell back: timeout | error | circuit_open | budget | validator", nullable=True)
    validator_rejections: Mapped[int] = col(Integer, "Responses rejected by the server-side validator", default=0)
    prompt_tokens: Mapped[int] = col(Integer, "Prompt tokens", default=0)
    completion_tokens: Mapped[int] = col(Integer, "Completion tokens", default=0)
    latency_ms: Mapped[int] = col(Integer, "Latency", default=0)
    created_at: Mapped[datetime] = _created()


class TelemetryEvent(Base):
    __tablename__ = "telemetry_events"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    session_id: Mapped[int | None] = col(Integer, "Session", nullable=True)
    item_id: Mapped[str | None] = col(String(80), "Item", nullable=True)
    type: Mapped[str] = col(String(40), "Event type", index=True)
    payload_json: Mapped[dict] = col(JSON, "Payload", default=dict)
    client_ts: Mapped[float | None] = col(Float, "Client epoch ms (informational)", nullable=True)
    created_at: Mapped[datetime] = _created()


class RetentionGap(Base):
    __tablename__ = "retention_gap"
    id: Mapped[int] = _id()
    learner_id: Mapped[int] = _learner()
    p_assisted: Mapped[float] = col(Float, "Proportion correct, assisted post-test")
    p_unassisted_post: Mapped[float | None] = col(Float, "Proportion correct, unassisted post-test", nullable=True)
    p_unassisted_delayed: Mapped[float] = col(Float, "Proportion correct, delayed transfer test")
    rgi: Mapped[float] = col(Float, "RGI = p_assisted - p_unassisted_delayed")
    created_at: Mapped[datetime] = _created()


APPEND_ONLY = [ContentVersion, Consent, Attempt, Skip, CoinLedger, AssistanceEvent, AssistancePayload,
               TierTransition, GateAttempt, PasteEvent, MasteryEstimate, DifficultyUpdate, SpacingReview, Decision, PetEvent,
               InstrumentResponse, JudgedResponse, LLMCall, TelemetryEvent, RetentionGap]
_ENGAGEMENT_COLS = {"engaged", "engagement_evidence", "resolved_at"}


def _guard(cls):
    @event.listens_for(cls, "before_update")
    def _no_update(mapper, conn, target):
        if cls is AssistanceEvent:
            state = inspect(target)
            changed = {a.key for a in state.attrs if a.history.has_changes()}
            if changed <= _ENGAGEMENT_COLS and state.committed_state.get("engaged", None) is None:
                return
        raise RuntimeError(f"{cls.__tablename__} is append-only")

    @event.listens_for(cls, "before_delete")
    def _no_delete(*_):
        raise RuntimeError(f"{cls.__tablename__} is append-only")


for _cls in APPEND_ONLY:
    _guard(_cls)
