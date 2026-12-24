"""Learner data: what is captured, and what reaches the CSV export."""
import csv
from datetime import timedelta

from sqlalchemy import select

from app.core.db import SessionLocal, now
from app.core.models import Enrolment, InstrumentResponse, Learner, TelemetryEvent
from app.research import instruments
from app.core.accounts import is_test_account
from scripts.export import UNITS, export
from conftest import H, answer, client_for, make_learner, serve


def _rows(path, pseudo):
    with open(path, newline="") as f:
        return [r for r in csv.DictReader(f) if r["pseudo_id"] == pseudo]


def _pseudo(lid):
    with SessionLocal() as db:
        return db.get(Learner, lid).pseudo_id


def _background():
    return {q["key"]: q["options"][0][0] for q in instruments.BACKGROUND}


def test_background_and_baseline_are_offered_then_stored():
    lid = make_learner("B")
    c = client_for(lid)
    assert "/background" in c.get("/assess/home").text
    assert "Please choose" in c.post("/background", data={**_background(), "role": "bogus"}).text
    c.post("/background", data={**_background(), "gender": "no_answer"})
    home = c.get("/assess/home").text
    assert "/background" not in home and "/survey/baseline" in home
    form = {f"{k}.{i['key']}": "3" for k, ins in instruments.instruments_for("baseline").items() for i in ins["items"]}
    c.post("/survey/baseline", data=form)
    c.post("/survey/baseline", data=form)   # a double submit is stored once
    assert "/survey/baseline" not in c.get("/assess/home").text
    with SessionLocal() as db:
        assert db.query(InstrumentResponse).filter_by(learner_id=lid, wave="baseline").count() == len(form)
        assert db.get(Learner, lid).profile_json["gender"] == "no_answer"


def test_delayed_test_asks_for_a_prediction_before_and_after(tmp_path):
    lid = make_learner("B")
    c = client_for(lid)
    with SessionLocal() as db:
        db.add(Enrolment(learner_id=lid, delayed_due_at=now() - timedelta(minutes=1)))
        db.commit()
    assert 'name="moment" value="before"' in c.get("/assess/delayed").text
    c.post("/assess/delayed/predict", data={"moment": "before", "value": "99"})
    assert 'value="before"' in c.get("/assess/delayed").text      # out of range: asked again
    c.post("/assess/delayed/predict", data={"moment": "before", "value": "9"})
    items = instruments.items_for("delayed", "D")
    assert 'id="page-data"' in c.get("/assess/delayed").text
    for it in items:
        c.post("/api/assess/answer", headers=H, json={"kind": "delayed", "item_id": it["id"], "answer": {"text": "?"}, "telemetry": {}})
    assert "One last question" in c.get("/assess/home").text
    c.post("/assess/delayed/predict", data={"moment": "after", "value": "3"})
    c.post("/assess/delayed/predict", data={"moment": "after", "value": "5"})   # only the first answer counts
    assert "/survey/delayed" in c.get("/assess/home").text
    export(tmp_path, include_test=True)
    r = _rows(tmp_path / "learner_summary.csv", _pseudo(lid))[0]
    assert float(r["predicted_before"]) == round(9 / len(items), 4) and float(r["predicted_after"]) == round(3 / len(items), 4)
    assert abs(float(r["calibration_error_after"]) - abs(float(r["predicted_after"]) - float(r["delayed"]))) < 1e-3


def test_new_events_are_accepted_and_other_ai_use_is_asked_once_a_session():
    lid = make_learner("B")
    c = client_for(lid)
    for _ in range(4):
        ctx, it = serve(c, lid)
        assert '"ask_checkin": false' in c.get("/learn").text
        answer(c, it, True)
    assert '"ask_checkin": true' in c.get("/learn").text
    events = [{"type": t, "payload": p} for t, p in (("run_result", {"passed": 1, "total": 2}), ("edit", {"edits": 4, "length": 30}),
              ("paste", {"chars": 90, "edits_before": 0}), ("nudge_shown", {"quiet_ms": 45000}),
              ("panel_open", {"since_nudge_ms": 1500}), ("external_ai", {"value": 1}), ("not_a_type", {}))]
    assert c.post("/api/events", headers=H, json={"item_id": it["id"], "events": events}).json()["accepted"] == 6
    assert '"ask_checkin": false' in c.get("/learn").text
    with SessionLocal() as db:
        assert db.query(InstrumentResponse).filter_by(learner_id=lid, instrument="external_ai_use").one().value == 1
        assert db.scalar(select(TelemetryEvent).where(TelemetryEvent.learner_id == lid, TelemetryEvent.type == "run_result")).payload_json["total"] == 2


def test_summaries_separate_solves_with_and_without_help(tmp_path):
    lid = make_learner("B")
    c = client_for(lid)
    _, first = serve(c, lid)
    answer(c, first, True)                       # solved alone
    _, second = serve(c, lid)
    c.post("/api/assist", headers=H, json={"item_id": second["id"]})
    answer(c, second, True)                      # solved after asking for help
    counts = export(tmp_path, include_test=True)
    assert set(UNITS) <= set(counts) and all((tmp_path / f"{u}.csv").exists() for u in UNITS)
    p = _pseudo(lid)
    s = _rows(tmp_path / "learner_summary.csv", p)[0]
    assert (s["answers"], s["correct"], s["unassisted_solves"], s["assisted_solves"], s["help_requested"]) == ("2", "2", "1", "1", "1")
    assert float(s["active_min"]) == 1.0 and s["sessions"] == "1" and s["median_help_to_solve_s"] != ""
    tp = _rows(tmp_path / "topic_summary.csv", p)[0]
    assert tp["best_unassisted_streak"] == "1" and float(tp["min_to_first_unassisted"]) == 0.5 and tp["deepest_help"]
    assert _rows(tmp_path / "assistance_text.csv", p)[0]["text"]


def test_export_covers_everyone_and_keeps_contacts_apart(tmp_path):
    ids = {k: make_learner("B") for k in ("person", "closed", "left", "test")}
    with SessionLocal() as db:
        for k in ("person", "closed", "left"):
            l = db.get(Learner, ids[k])
            l.email, l.first_name, l.last_name = f"{k}@real-mail.com", "Zebedee", "Quux"
            l.consent_version, l.research_choice = None, "left" if k == "left" else None      # nobody has to opt in
        db.get(Learner, ids["closed"]).withdrawn_at = now()
        db.commit()
    counts = export(tmp_path)
    who = _rows(tmp_path / "learner_contact.csv", _pseudo(ids["person"]))[0]
    assert (who["first_name"], who["last_name"], who["email"]) == ("Zebedee", "Quux", "person@real-mail.com")
    assert _rows(tmp_path / "learner.csv", _pseudo(ids["person"])) and counts["left_out"]["test account"] >= 1
    rest = "".join(p.read_text() for p in tmp_path.glob("*.csv") if p.name != "learner_contact.csv")
    assert "Zebedee" not in rest and "real-mail" not in rest
    everything = rest + (tmp_path / "learner_contact.csv").read_text()
    assert not any(_pseudo(ids[k]) in everything for k in ("closed", "left", "test"))
    assert is_test_account("a@sim.quilt") and is_test_account("a@example.com") and not is_test_account("a@gmail.com")
