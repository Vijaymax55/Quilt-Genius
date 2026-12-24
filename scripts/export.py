"""Analysis export: CSV files, one per unit of analysis, plus a data dictionary.

  python scripts/export.py [out_dir] [--include-test]        (default: exports/<date>)

  learner_summary.csv   one row per learner: test scores, predictions, time, solves with and without help
  topic_summary.csv     one row per learner and topic: solves with and without help, help depth, mastery
  learner.csv           profile and background answers
  learner_contact.csv   name and email for each pseudo_id (personal data: keep it private)
  <unit>.csv            every record behind the summaries (see UNITS)
  data_dictionary.csv   what each column means

Everyone who uses Quilt is included, except closed accounts, admins, test accounts and anyone who asked to be left out.
Names and emails are written to learner_contact.csv ONLY; every other file identifies people by pseudo_id, so those files can
be shared for analysis without it. Passwords, IP addresses and pictures are never exported. Free-text columns hold what the
learner wrote, so check them for personal details before sharing.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.accounts import is_test_account  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.models import (AssessmentSession, AssistanceEvent, AssistancePayload, Attempt, CoinLedger, Consent, Decision, DifficultyUpdate,  # noqa: E402
                             Enrolment, GateAttempt, InstrumentResponse, JudgedResponse, Learner, LearnSession, LLMCall,
                             MasteryEstimate, PasteEvent, PetEvent, RetentionGap, Skip, SpacingReview, TelemetryEvent,
                             TierTransition)
from app.research.instruments import BACKGROUND, items_for  # noqa: E402

NEVER = {"email", "password_hash", "ip", "profile_image", "to_addr", "current_item_id", "first_name", "last_name", "avatar",
         "profile_json"}  # profile_json is written out as one column per answer
UNITS = {"attempt": Attempt, "assistance_event": AssistanceEvent, "tier_transition": TierTransition,
         "spacing_review": SpacingReview, "skip": Skip, "gate_attempt": GateAttempt, "paste_event": PasteEvent,
         "judged_response": JudgedResponse, "instrument_response": InstrumentResponse, "retention_gap": RetentionGap,
         "clickstream": TelemetryEvent, "mastery_estimate": MasteryEstimate, "difficulty_update": DifficultyUpdate, "adaptive_decision": Decision,
         "learn_session": LearnSession, "assessment_session": AssessmentSession, "enrolment": Enrolment,
         "coin_ledger": CoinLedger, "pet_event": PetEvent, "llm_call": LLMCall, "consent": Consent}
PRACTICE = ("practice", "interleave", "warmup")
HELP_DEPTH = ["question", "hint_conceptual", "nudge", "hint_locational", "hint_specific", "direction", "faded_steps", "worked_example", "answer_in_words"]  # light to heavy
LARGE_PASTE = 80  # characters

TOPIC_COLS = {
    "module": "Module id", "topic": "Topic id", "answers": "Practice answers submitted", "correct": "Correct practice answers",
    "unassisted_solves": "Correct with no help shown on that question beforehand (the paper's u)",
    "assisted_solves": "Correct after help was shown on that question",
    "best_unassisted_streak": "Longest run of consecutive unassisted solves (the paper's s); a wrong answer or an assisted solve resets it",
    "active_min": "Active minutes on practice answers",
    "min_to_first_unassisted": "Active practice minutes up to and including the first unassisted solve; empty if none",
    "help_requested": "Times the learner asked for a hint (chat messages not counted)", "help_after_wrong": "Times help was shown after a wrong answer",
    "deepest_help": "Heaviest authored help shown: " + " < ".join(HELP_DEPTH), "final_mastery": "Last mastery estimate, 0 to 1"}
SUMMARY_COLS = {
    "arm": "Group label (everyone who signs up is B)", "started_at": "First question served (UTC)",
    "sessions": "Learning sessions with at least one practice answer", "active_days": "Days with at least one practice answer",
    "active_min": "Active minutes on practice answers", "answers": "Practice answers submitted", "correct": "Correct practice answers",
    "unassisted_solves": "Correct with no help shown beforehand", "assisted_solves": "Correct after help was shown",
    "unassisted_share": "unassisted_solves / correct", "help_requested": "Times the learner asked for a hint (chat messages not counted)",
    "help_after_wrong": "Times help was shown after a wrong answer", "chat_messages": "Messages sent to the companion",
    "median_help_to_solve_s": "Median seconds from the last help to the correct answer on the same question (short = possible help abuse)",
    "offers_shown": "Times help was offered after a quiet spell", "offers_taken": "Offers followed by opening help within 60 seconds",
    "runs": "Times code was run before submitting", "large_external_pastes": f"Pastes of {LARGE_PASTE}+ characters from outside the page",
    "other_ai_max": "Highest self-reported use of other AI tools in a session: 0 no, 1 a little, 2 a lot",
    "modules_passed": "Module gates passed", "finished": "Both end-of-course tests done",
    "pretest": "Pre-test score, 0 to 1", "post_assisted": "End-of-course score with help, 0 to 1",
    "post_unassisted": "End-of-course score without help, 0 to 1", "delayed": "Delayed test score without help, 0 to 1 (primary outcome)",
    "predicted_before": "Predicted delayed score before the test, 0 to 1", "predicted_after": "Predicted delayed score after the test, 0 to 1",
    "calibration_error_before": "abs(predicted_before - delayed)", "calibration_error_after": "abs(predicted_after - delayed)",
    "retention_gap": "post_assisted - delayed"}


def cell(v):
    return json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (dict, list)) else v


def _minutes(rows) -> float:
    return round(sum(a.active_ms or 0 for a in rows) / 60000, 2)


def _solves(rows) -> dict:
    un = [a for a in rows if a.correct and not a.hint_taken]
    return {"answers": len(rows), "correct": sum(a.correct for a in rows), "unassisted_solves": len(un),
            "assisted_solves": sum(a.correct and a.hint_taken for a in rows), "active_min": _minutes(rows)}


def topic_row(attempts: list, help_: list, mastery: float | None) -> dict:
    best = run = 0
    first = None
    for i, a in enumerate(attempts):
        run = run + 1 if a.correct and not a.hint_taken else 0
        best = max(best, run)
        if run and first is None:
            first = _minutes(attempts[:i + 1])
    depth = [HELP_DEPTH.index(e.assistance_kind) for e in help_ if e.assistance_kind in HELP_DEPTH]
    return {**_solves(attempts), "best_unassisted_streak": best, "min_to_first_unassisted": first,
            "help_requested": sum(e.trigger == "request" and e.assistance_kind not in ("none", "llm_chat") for e in help_),
            "help_after_wrong": sum(e.trigger == "failure" and e.assistance_kind != "none" for e in help_),
            "deepest_help": HELP_DEPTH[max(depth)] if depth else None, "final_mastery": mastery}


def learner_row(l: Learner, d: dict) -> dict:
    att = [a for a in d["attempt"] if a.context in PRACTICE]
    help_ = [e for e in d["assistance_event"] if e.assistance_kind != "none"]
    gaps = []
    for a in att:
        if a.correct and a.hint_taken:
            before = [e.created_at for e in help_ if e.item_id == a.item_id and e.created_at <= a.created_at]
            if before:
                gaps.append((a.created_at - max(before)).total_seconds())
    scores = {s.kind: s.score for s in d["assessment_session"] if s.submitted_at}
    out = {"arm": l.arm, **_solves(att), "started_at": min((e.started_at for e in d["enrolment"]), default=None),
           "sessions": len({a.session_id for a in att if a.session_id}), "active_days": len({a.created_at.date() for a in att}),
           "help_requested": sum(e.trigger == "request" and e.assistance_kind != "llm_chat" for e in help_),
           "help_after_wrong": sum(e.trigger == "failure" for e in help_),
           "chat_messages": sum(e.assistance_kind == "llm_chat" for e in help_),
           "median_help_to_solve_s": round(median(gaps), 1) if gaps else None,
           "offers_shown": sum(e.type == "nudge_shown" for e in d["clickstream"]),
           "offers_taken": sum(e.type == "panel_open" and (e.payload_json or {}).get("since_nudge_ms") is not None
                               and e.payload_json["since_nudge_ms"] <= 60000 for e in d["clickstream"]),
           "runs": sum(a.runs_before_submit or 0 for a in att),
           "large_external_pastes": sum(p.source == "external" and p.chars >= LARGE_PASTE for p in d["paste_event"]),
           "other_ai_max": max((r.value for r in d["instrument_response"] if r.instrument == "external_ai_use"), default=None),
           "modules_passed": len({g.module for g in d["gate_attempt"] if g.gate_kind == "module" and g.passed}),
           "finished": {"post_assisted", "post_unassisted"} <= set(scores)}
    out["unassisted_share"] = round(out["unassisted_solves"] / out["correct"], 4) if out["correct"] else None
    for kind in ("pretest", "post_assisted", "post_unassisted", "delayed"):
        out[kind] = scores.get(kind)
    n = len(items_for("delayed", "D"))
    for moment in ("before", "after"):
        p = next((r.value for r in d["instrument_response"] if r.instrument == "score_prediction" and r.item_key == moment), None)
        out[f"predicted_{moment}"] = round(p / n, 4) if p is not None else None
        out[f"calibration_error_{moment}"] = (round(abs(p / n - scores["delayed"]), 4)
                                              if p is not None and scores.get("delayed") is not None else None)
    out["retention_gap"] = (round(scores["post_assisted"] - scores["delayed"], 4)
                            if scores.get("post_assisted") is not None and scores.get("delayed") is not None else None)
    return out


def export(out_dir: Path, include_test: bool = False) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts, dictionary = {}, []

    def write(name: str, header: list, rows) -> None:
        n = 0
        with open(out_dir / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            for r in rows:
                w.writerow([cell(v) for v in r])
                n += 1
        counts[name] = n

    with SessionLocal() as db:
        everyone = db.scalars(select(Learner)).all()
        reasons = Counter()
        learners = {}
        for l in everyone:
            why = ("test account" if is_test_account(l.email) and not include_test else "admin" if l.is_admin else
                   "withdrawn" if l.withdrawn_at else "asked to be left out" if l.research_choice in ("declined", "left") else None)
            if why:
                reasons[why] += 1
            else:
                learners[l.id] = l

        background = [q["key"] for q in BACKGROUND]
        extra = sorted({k for l in learners.values() for k in (l.profile_json or {})} - set(background))
        lcols = [c for c in Learner.__table__.columns if c.name not in NEVER and c.name != "id"]
        write("learner", [c.name for c in lcols] + background + extra,
              ([getattr(l, c.name) for c in lcols] + [(l.profile_json or {}).get(k) for k in background + extra] for l in learners.values()))
        dictionary += [("learner", c.name, str(c.type), c.comment or "") for c in lcols]
        dictionary += [("learner", q["key"], "VARCHAR", q["text"] + " Options: " + ", ".join(o[0] for o in q["options"]) + ", no_answer")
                       for q in BACKGROUND] + [("learner", k, "VARCHAR", "Earlier profile answer") for k in extra]

        write("learner_contact", ["pseudo_id", "first_name", "last_name", "email", "created_at"],
              ([l.pseudo_id, l.first_name, l.last_name, l.email, l.created_at] for l in learners.values()))
        dictionary += [("learner_contact", c, "VARCHAR", d) for c, d in (("pseudo_id", "Pseudonymous learner id"), ("first_name", "First name"),
                       ("last_name", "Last name"), ("email", "Sign-in email"), ("created_at", "Account created (UTC)"))]

        data = {lid: defaultdict(list) for lid in learners}
        for unit, cls in UNITS.items():
            cols = [c for c in cls.__table__.columns if c.name not in NEVER]
            pk = list(cls.__table__.primary_key.columns)[0]
            rows = [r for r in db.scalars(select(cls).order_by(pk)).all() if r.learner_id in learners]
            for r in rows:
                data[r.learner_id][unit].append(r)
            write(unit, ["pseudo_id" if c.name == "learner_id" else c.name for c in cols],
                  ([learners[r.learner_id].pseudo_id if c.name == "learner_id" else getattr(r, c.name) for c in cols] for r in rows))
            dictionary += [(unit, "pseudo_id" if c.name == "learner_id" else c.name, str(c.type),
                            "Pseudonymous learner id" if c.name == "learner_id" else (c.comment or "")) for c in cols]

        owner = {e.id: learners[lid].pseudo_id for lid, d in data.items() for e in d["assistance_event"]}
        write("assistance_text", ["event_id", "pseudo_id", "learner_text", "text"],
              ([p.event_id, owner[p.event_id], p.learner_text, p.text]
               for p in db.scalars(select(AssistancePayload).order_by(AssistancePayload.event_id)) if p.event_id in owner))
        dictionary += [("assistance_text", "event_id", "INTEGER", "Row in assistance_event.csv"),
                       ("assistance_text", "pseudo_id", "VARCHAR", "Pseudonymous learner id"),
                       ("assistance_text", "learner_text", "TEXT", "Learner message that prompted it (chat)"),
                       ("assistance_text", "text", "TEXT", "Full text shown")]

        summary = [(l.pseudo_id, learner_row(l, data[lid])) for lid, l in learners.items()]
        write("learner_summary", ["pseudo_id", *SUMMARY_COLS], ([p] + [r[c] for c in SUMMARY_COLS] for p, r in summary))
        topics = []
        for lid, l in learners.items():
            by = defaultdict(list)
            for a in data[lid]["attempt"]:
                if a.context in PRACTICE:
                    by[(a.module, a.topic)].append(a)
            final = {m.topic: m.value for m in data[lid]["mastery_estimate"]}
            for (mod, topic), rows in by.items():
                help_ = [e for e in data[lid]["assistance_event"] if e.topic == topic]
                topics.append((l.pseudo_id, {"module": mod, "topic": topic, **topic_row(rows, help_, final.get(topic))}))
        write("topic_summary", ["pseudo_id", *TOPIC_COLS], ([p] + [r[c] for c in TOPIC_COLS] for p, r in topics))
        for name, cols in (("learner_summary", SUMMARY_COLS), ("topic_summary", TOPIC_COLS)):
            dictionary += [(name, "pseudo_id", "VARCHAR", "Pseudonymous learner id")] + [(name, c, "", text) for c, text in cols.items()]

    write("data_dictionary", ["file", "column", "type", "definition"], dictionary)
    counts["left_out"] = dict(reasons)
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description="Export learner data as CSV files")
    ap.add_argument("out_dir", nargs="?", type=Path, default=Path(__file__).resolve().parent.parent / "exports" / date.today().isoformat())
    ap.add_argument("--include-test", action="store_true", help="also export test accounts (example.com, *.quilt), for checking the export")
    args = ap.parse_args()
    counts = export(args.out_dir, include_test=args.include_test)
    left_out = counts.pop("left_out")
    print(f"wrote {args.out_dir}")
    for name, n in counts.items():
        print(f"  {name}.csv: {n} rows")
    print("left out: " + (", ".join(f"{n} {why}" for why, n in left_out.items()) or "nobody"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
