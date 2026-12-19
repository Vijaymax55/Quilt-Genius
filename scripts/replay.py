"""Rebuild concept_state and attempts from the append-only event log alone, and diff.

This is the answer to "was the manipulation actually delivered?". Walking the stored
events through the same pure fading function must reproduce, row for row:
  * every concept_state value (u, s, solved, fails, mercy, availability cap, gate)
  * every attempt's passed / assisted / mercy_used / submissions / checks / code / runs
and it must confirm that
  * every set of levels offered at problem_open equals the recomputed availability
  * every hint served was at a level that existed at that moment
  * every derived event (mercy_fired, level_closed, gate_opened) is where it should be.

Usage:  python scripts/replay.py      (exit status 1 on any mismatch)
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app import fading  # noqa: E402
from app.config import settings  # noqa: E402
from app.content import get_content  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Attempt, ConceptStateRow, Event, Participant  # noqa: E402
from app.policy import load_arm_map, rules_for  # noqa: E402

DERIVED = ("mercy_fired", "level_closed", "gate_opened")


def replay(db, arm_map: dict | None = None) -> list[str]:
    arm_map = arm_map or load_arm_map(settings.arm_map_path)
    content = get_content()
    diffs: list[str] = []

    for p in db.scalars(select(Participant).where(Participant.arm_code.is_not(None))):
        letter = arm_map[p.arm_code]
        states: dict[str, fading.ConceptState] = {}
        rules: dict = {}
        expected_derived, actual_derived = Counter(), Counter()
        att = defaultdict(lambda: {"passed": False, "assisted": False, "mercy_used": False, "submit_count": 0,
                                   "tests_passed": 0, "tests_total": None, "code_text": "", "run_count": 0})

        def concept_of(ev):
            if ev.problem_id and ev.problem_id in content.problems:
                return content.problems[ev.problem_id]["concept"]
            return (ev.payload_json or {}).get("concept")

        for ev in db.scalars(select(Event).where(Event.participant_id == p.id).order_by(Event.id)):
            t, pid, pl = ev.type, ev.problem_id, ev.payload_json or {}
            if t == "concept_start":
                c = pl["concept"]
                states[c] = fading.ConceptState()
                rules[c] = rules_for(letter, {"gate_rule": pl["gate_rule"], "l1_floor": pl["l1_floor"]})
                continue
            if t in DERIVED:
                actual_derived[(concept_of(ev), t)] += 1
                continue
            if t == "run" and pid and not att[pid]["passed"]:
                att[pid]["run_count"] += 1
            if t == "submit":
                a = att[pid]
                a["submit_count"] += 1
                a["tests_passed"], a["tests_total"], a["code_text"] = pl["passed"], pl["total"], pl["code"]
            if t not in fading.INPUT_EVENTS:
                continue
            c = concept_of(ev)
            if c not in states:
                diffs.append(f"{p.code}: event {ev.id} ({t}) before concept_start of {c}")
                continue
            before, r = states[c], rules[c]
            if t == "hint_request" and pl.get("level") not in fading.levels_available(before, r):
                diffs.append(f"{p.code}: event {ev.id} served L{pl.get('level')} which did not exist "
                             f"(available {fading.levels_available(before, r)})")
            after = fading.apply(before, t, pid, r)
            states[c] = after
            if t == "problem_open" and pl.get("levels_offered") != fading.levels_available(after, r):
                diffs.append(f"{p.code}: event {ev.id} offered {pl.get('levels_offered')}, "
                             f"recomputed {fading.levels_available(after, r)}")
            if after.mercy_open_for and after.mercy_open_for != before.mercy_open_for:
                expected_derived[(c, "mercy_fired")] += 1
                att[pid]["mercy_used"] = True
            expected_derived[(c, "level_closed")] += fading.max_level(before, r) - fading.max_level(after, r)
            if after.gate_open and not before.gate_open:
                expected_derived[(c, "gate_opened")] += 1
            if t == "pass":
                att[pid]["passed"] = True
                att[pid]["assisted"] = fading.is_assisted(after, pid) or att[pid]["mercy_used"]

        # ---- concept_state, row for row
        rows = {r.concept_id: r for r in db.scalars(select(ConceptStateRow).where(ConceptStateRow.participant_id == p.id))}
        if set(rows) != set(states):
            diffs.append(f"{p.code}: concepts in table {sorted(rows)} vs in log {sorted(states)}")
        for c, st in states.items():
            row = rows.get(c)
            if row is None:
                continue
            want = {"u": st.u, "s": st.s, "solved": st.solved, "consecutive_fails": st.consecutive_fails,
                    "current_problem_id": st.current_problem_id, "mercy_open_for": st.mercy_open_for,
                    "assisted_json": sorted(st.assisted), "max_level": fading.max_level(st, rules[c]),
                    "gate_open": st.gate_open, "gate_forced": st.gate_forced}
            got = {"u": row.u, "s": row.s, "solved": row.solved, "consecutive_fails": row.consecutive_fails,
                   "current_problem_id": row.current_problem_id, "mercy_open_for": row.mercy_open_for,
                   "assisted_json": sorted(row.assisted_json or []), "max_level": row.max_level,
                   "gate_open": row.gate_opened_at is not None, "gate_forced": row.gate_forced}
            for k in want:
                if want[k] != got[k]:
                    diffs.append(f"{p.code} {c}.{k}: log says {want[k]!r}, table says {got[k]!r}")

        # ---- derived events
        for key in set(expected_derived) | set(actual_derived):
            if expected_derived[key] != actual_derived[key]:
                diffs.append(f"{p.code} {key[0]} {key[1]}: expected {expected_derived[key]}, logged {actual_derived[key]}")

        # ---- attempts
        for a in db.scalars(select(Attempt).where(Attempt.participant_id == p.id)):
            want = att.get(a.problem_id)
            if want is None:
                continue  # opened, never submitted or run: nothing to reconstruct beyond problem_open
            got = {"passed": a.passed, "assisted": a.assisted, "mercy_used": a.mercy_used,
                   "submit_count": a.submit_count, "tests_passed": a.tests_passed,
                   "tests_total": a.tests_total if want["tests_total"] is not None else None,
                   "code_text": a.code_text, "run_count": a.run_count}
            for k in want:
                if want[k] != got[k]:
                    diffs.append(f"{p.code} attempt {a.problem_id}.{k}: log says {want[k]!r}, table says {got[k]!r}")
    return diffs


if __name__ == "__main__":
    with SessionLocal() as db:
        diffs = replay(db)
    for d in diffs:
        print("MISMATCH", d)
    print("replay: identical" if not diffs else f"replay: {len(diffs)} mismatch(es)")
    sys.exit(1 if diffs else 0)
