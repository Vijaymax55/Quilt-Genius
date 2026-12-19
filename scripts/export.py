"""One command -> the OSF dataset: every study table plus derived measures, as CSV and Parquet,
with a generated codebook (codebook.csv + codebook.md). Arms appear only as neutral codes P1-P4.

Never exported: login codes (they are credentials and the link to the identity store),
the identity store itself (a separate database), and the LLM request log.

Usage:  python scripts/export.py [--out exports/2026-12-01]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pyarrow as pa  # noqa: E402
import pyarrow.csv as pacsv  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402
from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, select  # noqa: E402

from app import models  # noqa: E402
from app.content import get_content  # noqa: E402
from app.db import Base, SessionLocal  # noqa: E402
from app.policy import SWITCHES  # noqa: E402
from app.taxonomy import CLASSES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EXCLUDE_COLUMNS = {("participants", "code")}
ACTIVE_GAP_CAP = 120  # seconds

# ------------------------------------------------------------- derived defs ---
DERIVED = {
    "derived_concept": {
        "participant_id": ("int", "Participant"),
        "arm_code": ("str", "Neutral arm code P1-P4"),
        "concept_id": ("str", "Concept"),
        "passes": ("int", "Passing attempts in the concept"),
        "unassisted_passes": ("int", "Passing attempts with assisted = false"),
        "unassisted_solve_rate": ("float", "unassisted_passes / passes (null if no passes)"),
        "time_to_first_unassisted_s": ("float", "Seconds from concept_start to the first unassisted pass (null if none)"),
        "gate_opened": ("bool", "The advancement gate opened"),
        "gate_forced": ("bool", "Pool exhausted without the gate opening"),
        "mastered": ("bool", "gate_opened and not gate_forced; forced concepts count as not mastered"),
    },
    "derived_hint_depth": {
        "participant_id": ("int", "Participant"), "concept_id": ("str", "Concept"),
        "level": ("int", "Hint level requested (1-4)"), "n": ("int", "Number of requests at this level"),
    },
    "derived_hint_latency": {
        "participant_id": ("int", "Participant"), "problem_id": ("str", "Problem"),
        "level": ("int", "Level of the hint shown"),
        "seconds_to_next_submit": ("float", "Seconds from hint_shown to the next submit (null if none): help-abuse proxy"),
    },
    "derived_help_avoidance": {
        "participant_id": ("int", "Participant"), "problem_id": ("str", "Problem"),
        "latency_s": ("float", "Seconds from salience_cue to the next help request, or to censoring"),
        "censored": ("bool", "No help request followed (censored at the pass or the last event on the problem)"),
    },
    "derived_errors": {
        "participant_id": ("int", "Participant"), "concept_id": ("str", "Concept"),
        "error_class": ("str", "Taxonomy class (app/taxonomy.py): " + "; ".join(CLASSES)),
        "n": ("int", "Failing submissions in this class"),
    },
    "derived_participant": {
        "participant_id": ("int", "Participant"), "arm_code": ("str", "Neutral arm code P1-P4"),
        "confirm_shown": ("int", "hint_confirm_shown events"),
        "confirm_declined": ("int", "hint_confirm_declined events"),
        "deliberation_rate": ("float", "confirm_declined / confirm_shown (null if none shown)"),
        "shepherding_index": ("int", "Chat prompts that reformulate an earlier prompt on the same problem with no intervening edit (chat arm)"),
        "straying": ("int", "Failing submissions after pasting code taken from a chat response (chat arm)"),
        "active_seconds": ("float", "Sum over sessions of inter-event gaps capped at 120 s"),
        "sessions": ("int", "Practice sessions started"),
        "mercy_fired": ("int", "Mercy reopenings"),
        "filter_triggered": ("int", "Guardrail rejections of generated L3 text"),
        "provider_failed": ("int", "LLM provider failures (reviewed text served instead)"),
    },
    "derived_session": {
        "session_id": ("int", "Session"), "participant_id": ("int", "Participant"),
        "active_seconds": ("float", "Sum of inter-event gaps capped at 120 s, recomputed from events"),
        "soft_boundary_s": ("float", "Seconds into the session when the soft end was shown (null if not reached)"),
        "passes": ("int", "Problems solved in the session"),
    },
    "derived_assessment": {
        "assessment_id": ("int", "Assessment"), "participant_id": ("int", "Participant"),
        "arm_code": ("str", "Neutral arm code P1-P4"), "kind": ("str", "pre | immediate | delayed"),
        "form_id": ("str", "Parallel form"), "final_score": ("float", "Final score"),
        "max_score": ("int", "Maximum score"),
        "prediction_gap": ("float", "predicted_score - final_score (calibration before)"),
        "postdiction_gap": ("float", "postdicted_score - final_score (calibration after)"),
        "blur_seconds": ("float", "Seconds out of focus"), "flagged": ("bool", "Blur over threshold (attention, not exclusion)"),
    },
    "derived_reliability": {
        "assessment_item_id": ("int", "Item double-scored for reliability"),
        "item_id": ("str", "Item"), "rater_1_points": ("float", "First rating"), "rater_2_points": ("float", "Second rating"),
    },
}

_ARROW = {"int": pa.int64(), "float": pa.float64(), "bool": pa.bool_(), "str": pa.string()}


def _arrow_type(col):
    t = col.type
    if isinstance(t, Boolean):
        return pa.bool_(), "bool"
    if isinstance(t, Integer):
        return pa.int64(), "int"
    if isinstance(t, Float):
        return pa.float64(), "float"
    if isinstance(t, DateTime):
        return pa.timestamp("us"), "timestamp (UTC)"
    return pa.string(), "str (JSON)" if isinstance(t, JSON) else "str"


def _write(out: Path, name: str, schema: pa.Schema, rows: list[dict]):
    table = pa.Table.from_pylist(rows, schema=schema)
    pq.write_table(table, out / f"{name}.parquet")
    pacsv.write_csv(table, out / f"{name}.csv")


def _secs(a: datetime, b: datetime) -> float:
    return round((b - a).total_seconds(), 3)


def derived(db, events_by_p, participants) -> dict[str, list[dict]]:
    content = get_content()
    concept_of = lambda pid: content.problems[pid]["concept"] if pid in content.problems else None
    out = {k: [] for k in DERIVED}
    attempts = {(a.participant_id, a.problem_id): a for a in db.scalars(select(models.Attempt))}
    states = {(r.participant_id, r.concept_id): r for r in db.scalars(select(models.ConceptStateRow))}

    for p in participants:
        evs = events_by_p.get(p.id, [])
        # --- per concept
        starts = {e.payload_json.get("concept"): e.server_ts for e in evs if e.type == "concept_start"}
        for c, started in starts.items():
            passes = [e for e in evs if e.type == "pass" and concept_of(e.problem_id) == c]
            unassisted = [e for e in passes if not attempts[(p.id, e.problem_id)].assisted]
            row = states.get((p.id, c))
            opened = bool(row and row.gate_opened_at)
            forced = bool(row and row.gate_forced)
            out["derived_concept"].append({
                "participant_id": p.id, "arm_code": p.arm_code, "concept_id": c, "passes": len(passes),
                "unassisted_passes": len(unassisted),
                "unassisted_solve_rate": round(len(unassisted) / len(passes), 4) if passes else None,
                "time_to_first_unassisted_s": _secs(started, unassisted[0].server_ts) if unassisted else None,
                "gate_opened": opened, "gate_forced": forced, "mastered": opened and not forced})
        # --- hint depth
        depth = Counter((concept_of(e.problem_id), e.payload_json.get("level")) for e in evs if e.type == "hint_request")
        for (c, lv), n in sorted(depth.items(), key=lambda kv: (str(kv[0][0]), kv[0][1] or 0)):
            out["derived_hint_depth"].append({"participant_id": p.id, "concept_id": c, "level": lv, "n": n})
        # --- per problem walks
        by_problem = defaultdict(list)
        for e in evs:
            if e.problem_id:
                by_problem[e.problem_id].append(e)
        sheph = stray = 0
        for pid, pe in by_problem.items():
            for i, e in enumerate(pe):
                if e.type == "hint_shown":
                    nxt = next((x for x in pe[i + 1:] if x.type == "submit"), None)
                    out["derived_hint_latency"].append({"participant_id": p.id, "problem_id": pid,
                                                        "level": e.payload_json.get("level"),
                                                        "seconds_to_next_submit": _secs(e.server_ts, nxt.server_ts) if nxt else None})
                if e.type == "salience_cue":
                    end = None
                    for x in pe[i + 1:]:
                        if x.type in ("hint_request", "chat_prompt"):
                            out["derived_help_avoidance"].append({"participant_id": p.id, "problem_id": pid,
                                                                  "latency_s": _secs(e.server_ts, x.server_ts), "censored": False})
                            break
                        if x.type == "pass":
                            end = x
                            break
                    else:
                        end = pe[-1]
                    if end is not None:
                        out["derived_help_avoidance"].append({"participant_id": p.id, "problem_id": pid,
                                                              "latency_s": _secs(e.server_ts, end.server_ts), "censored": True})
            # shepherding: a chat prompt following an earlier prompt with no edit in between
            seen_prompt, edited = False, False
            last_paste_from_chat = False
            for e in pe:
                if e.type == "edit":
                    edited = True
                elif e.type == "chat_prompt":
                    if seen_prompt and not edited:
                        sheph += 1
                    seen_prompt, edited = True, False
                elif e.type == "paste":
                    last_paste_from_chat = bool(e.payload_json.get("from_chat"))
                elif e.type == "fail":
                    if last_paste_from_chat:
                        stray += 1
                    last_paste_from_chat = False
                elif e.type == "pass":
                    last_paste_from_chat = False
        # --- errors
        errs = Counter((concept_of(e.problem_id), e.payload_json.get("error_class")) for e in evs if e.type == "fail")
        for (c, cls), n in sorted(errs.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
            out["derived_errors"].append({"participant_id": p.id, "concept_id": c, "error_class": cls, "n": n})
        # --- sessions
        by_session = defaultdict(list)
        for e in evs:
            if e.session_id:
                by_session[e.session_id].append(e)
        total_active = 0.0
        for sid, se in sorted(by_session.items()):
            active = sum(min(_secs(a.server_ts, b.server_ts), ACTIVE_GAP_CAP) for a, b in zip(se, se[1:]))
            total_active += active
            soft = next((e for e in se if e.type == "session_soft_boundary"), None)
            out["derived_session"].append({"session_id": sid, "participant_id": p.id, "active_seconds": round(active, 3),
                                           "soft_boundary_s": _secs(se[0].server_ts, soft.server_ts) if soft else None,
                                           "passes": sum(1 for e in se if e.type == "pass")})
        shown = sum(1 for e in evs if e.type == "hint_confirm_shown")
        declined = sum(1 for e in evs if e.type == "hint_confirm_declined")
        out["derived_participant"].append({
            "participant_id": p.id, "arm_code": p.arm_code, "confirm_shown": shown, "confirm_declined": declined,
            "deliberation_rate": round(declined / shown, 4) if shown else None,
            "shepherding_index": sheph, "straying": stray, "active_seconds": round(total_active, 3),
            "sessions": sum(1 for e in evs if e.type == "session_start"),
            "mercy_fired": sum(1 for e in evs if e.type == "mercy_fired"),
            "filter_triggered": sum(1 for e in evs if e.type == "filter_triggered"),
            "provider_failed": sum(1 for e in evs if e.type == "provider_failed")})

    arm = {p.id: p.arm_code for p in participants}
    for a in db.scalars(select(models.Assessment)):
        gap = lambda x: round(x - a.final_score, 2) if x is not None and a.final_score is not None else None
        out["derived_assessment"].append({
            "assessment_id": a.id, "participant_id": a.participant_id, "arm_code": arm.get(a.participant_id),
            "kind": a.kind, "form_id": a.form_id, "final_score": a.final_score, "max_score": a.max_score,
            "prediction_gap": gap(a.predicted_score), "postdiction_gap": gap(a.postdicted_score),
            "blur_seconds": a.blur_seconds, "flagged": a.flagged})
    ratings = defaultdict(list)
    for r in db.scalars(select(models.Rating).order_by(models.Rating.id)):
        ratings[r.assessment_item_id].append(r.points)
    items = {i.id: i.item_id for i in db.scalars(select(models.AssessmentItem))}
    for item_row, pts in sorted(ratings.items()):
        if len(pts) >= 2:
            out["derived_reliability"].append({"assessment_item_id": item_row, "item_id": items.get(item_row),
                                               "rater_1_points": pts[0], "rater_2_points": pts[1]})
    return out


def export(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    codebook: list[dict] = []
    with SessionLocal() as db:
        for table in Base.metadata.sorted_tables:
            cols = [c for c in table.columns if (table.name, c.name) not in EXCLUDE_COLUMNS]
            schema = pa.schema([(c.name, _arrow_type(c)[0]) for c in cols])
            rows = []
            for r in db.execute(select(*cols)).mappings():
                row = dict(r)
                for c in cols:
                    if isinstance(c.type, JSON) and row[c.name] is not None:
                        row[c.name] = json.dumps(row[c.name], sort_keys=True)
                rows.append(row)
            _write(out, table.name, schema, rows)
            codebook += [{"table": table.name, "column": c.name, "type": _arrow_type(c)[1], "definition": c.comment or ""}
                         for c in cols]
        participants = db.scalars(select(models.Participant)).all()
        events_by_p = defaultdict(list)
        for e in db.scalars(select(models.Event).order_by(models.Event.id)):
            events_by_p[e.participant_id].append(e)
        for name, rows in derived(db, events_by_p, participants).items():
            spec = DERIVED[name]
            _write(out, name, pa.schema([(k, _ARROW[t]) for k, (t, _) in spec.items()]), rows)
            codebook += [{"table": name, "column": k, "type": t, "definition": d} for k, (t, d) in spec.items()]

    with open(out / "codebook.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["table", "column", "type", "definition"])
        w.writeheader()
        w.writerows(codebook)
    md = ["# Quilt dataset codebook", "", f"Generated {datetime.now().isoformat(timespec='seconds')}. "
          "Arms appear only as neutral codes P1-P4; the map to policies is held outside this dataset.", ""]
    for tname in dict.fromkeys(r["table"] for r in codebook):
        md += [f"## {tname}", "", "| column | type | definition |", "| --- | --- | --- |"]
        md += [f"| `{r['column']}` | {r['type']} | {r['definition']} |" for r in codebook if r["table"] == tname]
        md.append("")
    (out / "codebook.md").write_text("\n".join(md))
    meta = {"generated_at": datetime.now().isoformat(timespec="seconds"), "content_hash": get_content().hash,
            "switches": SWITCHES, "tables": sorted({r["table"] for r in codebook})}
    (out / "export_meta.json").write_text(json.dumps(meta, indent=2))
    return {"codebook": codebook, "meta": meta}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "exports" / date.today().isoformat()))
    a = ap.parse_args()
    result = export(Path(a.out))
    undefined = [f"{r['table']}.{r['column']}" for r in result["codebook"] if not r["definition"].strip()]
    print(f"exported {len(result['meta']['tables'])} tables to {a.out}")
    if undefined:
        print("UNDEFINED columns:", ", ".join(undefined))
        sys.exit(1)
    print("codebook: every column defined")
