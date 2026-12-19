"""SQLAlchemy models. Every column's `comment` is its codebook definition.

Names, emails and any other identifiers are NOT here: they live in a separate
identity database (scripts/identities.py), linked only by participant code.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint, event)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, now


def col(type_, comment, *args, **kw):
    return mapped_column(type_, *args, comment=comment, **kw)


class Participant(Base):
    __tablename__ = "participants"
    id: Mapped[int] = col(Integer, "Internal participant id", primary_key=True)
    code: Mapped[str] = col(String(32), "Login handle; carries no name", unique=True, index=True)
    arm_code: Mapped[str | None] = col(String(4), "Neutral arm code P1-P4 (null until the sealed allocation is imported)", nullable=True)
    stratum: Mapped[str | None] = col(String(32), "Randomisation stratum (from the pre-test)", nullable=True)
    consented_at: Mapped[datetime | None] = col(DateTime, "When consent was recorded (UTC)", nullable=True)
    withdrawn_at: Mapped[datetime | None] = col(DateTime, "When the participant withdrew (UTC)", nullable=True)
    post_study_unlocked: Mapped[bool] = col(Boolean, "Post-study access granted after the delayed test", default=False)
    learner_group: Mapped[str | None] = col(String(12), "Tutor mode: 'school' or 'adult' (self-reported at sign-up)", nullable=True)
    guardian_consent: Mapped[bool] = col(Boolean, "Tutor mode: a parent or guardian confirmed consent (required for school learners)", default=False)
    created_at: Mapped[datetime] = col(DateTime, "When the code was enrolled (UTC)", default=now)


class Assignment(Base):
    __tablename__ = "assignments"
    id: Mapped[int] = col(Integer, "Row id", primary_key=True)
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), unique=True)
    arm_code: Mapped[str] = col(String(4), "Neutral arm code P1-P4 as allocated")
    block_id: Mapped[str] = col(String(32), "Permuted block the allocation came from")
    allocated_at: Mapped[datetime] = col(DateTime, "Allocation time written by the external randomiser")
    source_file_hash: Mapped[str] = col(String(64), "sha256 of the imported allocation file")
    imported_at: Mapped[datetime] = col(DateTime, "When Quilt imported the row (UTC)", default=now)


class Concept(Base):
    __tablename__ = "concepts"
    id: Mapped[str] = col(String(40), "Concept id (same as slug)", primary_key=True)
    order_index: Mapped[int] = col(Integer, "Prerequisite order, 1 = first")
    slug: Mapped[str] = col(String(40), "Stable slug")
    display_name: Mapped[str] = col(String(80), "Name shown to learners")


class Problem(Base):
    __tablename__ = "problems"
    id: Mapped[str] = col(String(60), "Problem id, e.g. loops.03", primary_key=True)
    concept_id: Mapped[str] = col(String(40), "Concept", ForeignKey("concepts.id"), index=True)
    title: Mapped[str] = col(String(120), "Short title")
    prompt_md: Mapped[str] = col(Text, "Problem statement (Markdown-lite)")
    starter_code: Mapped[str] = col(Text, "Code the editor opens with")
    reference_solution: Mapped[str] = col(Text, "Reference solution; never sent to the browser")
    tests_json: Mapped[list] = col(JSON, "Test suite run by the harness")
    kc_count: Mapped[int] = col(Integer, "Number of knowledge components exercised (difficulty rubric)")
    ref_solution_lines: Mapped[int] = col(Integer, "Non-blank lines in the reference solution (difficulty rubric)")
    has_edge_case: Mapped[bool] = col(Boolean, "Whether the tests include an edge case (difficulty rubric)")
    pilot_solve_rate: Mapped[float | None] = col(Float, "Observed solve rate in the pilot", nullable=True)
    content_hash: Mapped[str] = col(String(64), "sha256 of the problem's YAML entry")


class StudySession(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = col(Integer, "Session id", primary_key=True)
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), index=True)
    ordinal: Mapped[int] = col(Integer, "1 = first practice session")
    started_at: Mapped[datetime] = col(DateTime, "Session start (UTC)", default=now)
    ended_at: Mapped[datetime | None] = col(DateTime, "Last activity in the session (UTC)", nullable=True)
    active_seconds: Mapped[float] = col(Float, "Sum of inter-event gaps capped at 120 s", default=0.0)


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (UniqueConstraint("participant_id", "problem_id"),)
    id: Mapped[int] = col(Integer, "Attempt id (one per participant per problem)", primary_key=True)
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), index=True)
    problem_id: Mapped[str] = col(String(60), "Problem", ForeignKey("problems.id"))
    concept_id: Mapped[str] = col(String(40), "Concept of the problem")
    session_id: Mapped[int | None] = col(Integer, "Session in which the problem was first opened", ForeignKey("sessions.id"), nullable=True)
    opened_at: Mapped[datetime] = col(DateTime, "First open (UTC); start of the assistance window", default=now)
    submitted_at: Mapped[datetime | None] = col(DateTime, "Latest submission (UTC)", nullable=True)
    passed: Mapped[bool] = col(Boolean, "A submission passed every server-side check", default=False)
    assisted: Mapped[bool] = col(Boolean, "Help was taken between first open and the passing submission", default=False)
    mercy_used: Mapped[bool] = col(Boolean, "The mercy rule reopened a level for this problem", default=False)
    code_text: Mapped[str] = col(Text, "Code at the latest submission", default="")
    draft_code: Mapped[str] = col(Text, "Latest autosaved code (not a submission)", default="")
    run_count: Mapped[int] = col(Integer, "Local runs before the attempt closed", default=0)
    submit_count: Mapped[int] = col(Integer, "Server-graded submissions", default=0)
    tests_passed: Mapped[int] = col(Integer, "Checks passing at the latest submission", default=0)
    tests_total: Mapped[int] = col(Integer, "Checks in the suite", default=0)
    error_class: Mapped[str | None] = col(String(32), "Taxonomy class of the latest failing submission (app/taxonomy.py)", nullable=True)
    difficulty: Mapped[int] = col(Integer, "Difficulty of the problem within its topic (1 = easiest)", default=1)
    coins: Mapped[int] = col(Integer, "Tutor mode: super coins earned by the passing submission", default=0)


class ConceptStateRow(Base):
    """Materialised cache of the event log. scripts/replay.py must rebuild it exactly."""
    __tablename__ = "concept_state"
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), primary_key=True)
    concept_id: Mapped[str] = col(String(40), "Concept", ForeignKey("concepts.id"), primary_key=True)
    u: Mapped[int] = col(Integer, "Cumulative unassisted correct solves", default=0)
    s: Mapped[int] = col(Integer, "Current consecutive unassisted-solve streak", default=0)
    solved: Mapped[int] = col(Integer, "All correct solves, assisted or not", default=0)
    consecutive_fails: Mapped[int] = col(Integer, "Consecutive failing submissions on the current problem", default=0)
    current_problem_id: Mapped[str | None] = col(String(60), "Problem currently open in this concept", nullable=True)
    mercy_open_for: Mapped[str | None] = col(String(60), "Problem for which mercy reopened one level", nullable=True)
    assisted_json: Mapped[list] = col(JSON, "Problems in this concept on which help was taken", default=list)
    max_level: Mapped[int] = col(Integer, "Deepest hint level that exists (before mercy)", default=4)
    gate_opened_at: Mapped[datetime | None] = col(DateTime, "When the advancement gate opened (UTC)", nullable=True)
    gate_forced: Mapped[bool] = col(Boolean, "Pool exhausted without opening the gate; treat as not mastered", default=False)
    started_at: Mapped[datetime] = col(DateTime, "concept_start time (UTC)", default=now)
    level: Mapped[int] = col(Integer, "Tutor mode: current target difficulty in this topic (adapts to accuracy)", default=1)


class Hint(Base):
    __tablename__ = "hints"
    id: Mapped[int] = col(Integer, "Hint id", primary_key=True)
    attempt_id: Mapped[int] = col(Integer, "Attempt", ForeignKey("attempts.id"), index=True)
    level: Mapped[int] = col(Integer, "Level requested (1-4)")
    source: Mapped[str] = col(String(12), "reviewed | cached | live | fallback")
    confirm_shown_at: Mapped[datetime | None] = col(DateTime, "When the confirmation line was shown (client clock, informational)", nullable=True)
    opened_at: Mapped[datetime] = col(DateTime, "When the server served the hint (UTC)", default=now)
    dwell_ms: Mapped[int | None] = col(Integer, "Milliseconds between confirmation shown and decision", nullable=True)
    filter_triggered: Mapped[bool] = col(Boolean, "The guardrail rejected at least one generation", default=False)
    regenerated: Mapped[bool] = col(Boolean, "A second generation was requested after a rejection", default=False)
    downgraded_to: Mapped[int | None] = col(Integer, "Level actually served after a downgrade (2), else null", nullable=True)
    provider_failed: Mapped[bool] = col(Boolean, "The LLM provider failed or timed out", default=False)
    self_explanation_text: Mapped[str | None] = col(Text, "L4 self-explanation typed before the example opened", nullable=True)
    body_hash: Mapped[str] = col(String(64), "sha256 of the text served")


class L3Cache(Base):
    __tablename__ = "l3_cache"
    problem_id: Mapped[str] = col(String(60), "Problem", primary_key=True)
    code_hash: Mapped[str] = col(String(64), "sha256 of normalised learner code", primary_key=True)
    body: Mapped[str] = col(Text, "Filtered L3 text served for this code")
    created_at: Mapped[datetime] = col(DateTime, "Cached at (UTC)", default=now)


class ChatTurn(Base):
    __tablename__ = "chat_turns"
    id: Mapped[int] = col(Integer, "Turn id", primary_key=True)
    attempt_id: Mapped[int] = col(Integer, "Attempt", ForeignKey("attempts.id"), index=True)
    role: Mapped[str] = col(String(12), "user | assistant")
    content: Mapped[str] = col(Text, "Full text of the turn")
    token_count: Mapped[int] = col(Integer, "Tokens reported by the provider (0 for stub)", default=0)
    created_at: Mapped[datetime] = col(DateTime, "Server time (UTC)", default=now)


class Event(Base):
    """APPEND-ONLY. The source of truth. Never updated or deleted (enforced in ORM and DB triggers)."""
    __tablename__ = "events"
    id: Mapped[int] = col(Integer, "Monotone event id; the ordering key", primary_key=True)
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), index=True)
    session_id: Mapped[int | None] = col(Integer, "Session", nullable=True)
    problem_id: Mapped[str | None] = col(String(60), "Problem, when the event concerns one", nullable=True)
    server_ts: Mapped[datetime] = col(DateTime, "Server timestamp (UTC); authoritative", default=now)
    client_ts: Mapped[float | None] = col(Float, "Client epoch ms; stored, never used for ordering", nullable=True)
    type: Mapped[str] = col(String(40), "Event type (see README telemetry list)", index=True)
    payload_json: Mapped[dict] = col(JSON, "Event payload", default=dict)


@event.listens_for(Event, "before_update")
def _no_update(*_):
    raise RuntimeError("events is append-only")


@event.listens_for(Event, "before_delete")
def _no_delete(*_):
    raise RuntimeError("events is append-only")


class Assessment(Base):
    __tablename__ = "assessments"
    id: Mapped[int] = col(Integer, "Assessment id", primary_key=True)
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), index=True)
    kind: Mapped[str] = col(String(12), "pre | immediate | delayed")
    form_id: Mapped[str] = col(String(8), "Parallel form served (counterbalanced)")
    started_at: Mapped[datetime] = col(DateTime, "Start (UTC)", default=now)
    deadline_at: Mapped[datetime] = col(DateTime, "Server-side end of the time allowance (UTC)")
    submitted_at: Mapped[datetime | None] = col(DateTime, "Submission (UTC)", nullable=True)
    max_score: Mapped[int] = col(Integer, "Maximum points (3 per item)")
    auto_score: Mapped[float | None] = col(Float, "Automated score: 3 x share of checks passed, summed", nullable=True)
    rater_score: Mapped[float | None] = col(Float, "Blinded human rubric score (first rating per item)", nullable=True)
    final_score: Mapped[float | None] = col(Float, "Rater score when every item is rated, else auto score", nullable=True)
    predicted_score: Mapped[int | None] = col(Integer, "Self-prediction before the test", nullable=True)
    postdicted_score: Mapped[int | None] = col(Integer, "Self-estimate immediately after the test", nullable=True)
    blur_seconds: Mapped[float] = col(Float, "Seconds the test window was out of focus", default=0.0)
    paste_count: Mapped[int] = col(Integer, "Paste events during the test", default=0)
    flagged: Mapped[bool] = col(Boolean, "Blur over threshold: for analyst attention, never auto-excluded", default=False)


class AssessmentItem(Base):
    __tablename__ = "assessment_items"
    id: Mapped[int] = col(Integer, "Row id", primary_key=True)
    assessment_id: Mapped[int] = col(Integer, "Assessment", ForeignKey("assessments.id"), index=True)
    item_id: Mapped[str] = col(String(60), "Item id from the form")
    position: Mapped[int] = col(Integer, "1-based position in the form")
    code_text: Mapped[str] = col(Text, "Final code", default="")
    auto_pass: Mapped[bool] = col(Boolean, "All automated checks passed", default=False)
    tests_passed: Mapped[int] = col(Integer, "Checks passed", default=0)
    tests_total: Mapped[int] = col(Integer, "Checks in the item", default=0)
    rubric_points: Mapped[float | None] = col(Float, "Rubric points from the first blinded rating (0-3)", nullable=True)
    seconds_spent: Mapped[float] = col(Float, "Seconds the item was on screen", default=0.0)


class Rating(Base):
    __tablename__ = "ratings"
    id: Mapped[int] = col(Integer, "Rating id", primary_key=True)
    assessment_item_id: Mapped[int] = col(Integer, "Item rated", ForeignKey("assessment_items.id"), index=True)
    rater: Mapped[str] = col(String(40), "Rater handle")
    points: Mapped[float] = col(Float, "Rubric points 0-3")
    rated_at: Mapped[datetime] = col(DateTime, "UTC", default=now)


class SelfReport(Base):
    __tablename__ = "self_report"
    id: Mapped[int] = col(Integer, "Row id", primary_key=True)
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), index=True)
    instrument: Mapped[str] = col(String(40), "Instrument id (content/surveys.yaml)")
    wave: Mapped[str] = col(String(12), "pre | immediate | delayed")
    item_key: Mapped[str] = col(String(40), "Item key")
    value: Mapped[int] = col(Integer, "Response value")
    created_at: Mapped[datetime] = col(DateTime, "UTC", default=now)


class ExternalUse(Base):
    __tablename__ = "external_use"
    id: Mapped[int] = col(Integer, "Row id", primary_key=True)
    participant_id: Mapped[int] = col(Integer, "Participant", ForeignKey("participants.id"), index=True)
    session_id: Mapped[int] = col(Integer, "Session", ForeignKey("sessions.id"))
    self_reported_use: Mapped[str] = col(String(12), "Self-reported use of outside tools: none | some | a_lot")
    large_paste_count: Mapped[int] = col(Integer, "Pastes over 200 characters in the session")
