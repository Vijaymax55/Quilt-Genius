"""Spec §6 / Phase 3: the event log alone reconstructs concept_state and every attempt."""
import pytest
from sqlalchemy import text

from app.db import SessionLocal, engine
from app.models import ConceptStateRow, Participant
from scripts.replay import replay
from tests.conftest import H, current_problem, solve

ARM_MAP = {"P1": "A", "P2": "B", "P3": "C", "P4": "D"}


def test_replay_matches_row_for_row_through_hints_mercy_and_gate(participant_factory, client_for):
    code = participant_factory("C")
    c = client_for(code)
    solve(c, code)                       # u=1
    solve(c, code)                       # u=2 -> only L1, L2 exist
    c.get("/practice")
    prob = current_problem(code)
    for _ in range(3):                   # three failing submissions -> mercy reopens L3
        r = c.post("/api/submit", json={"code": "x = 1"}, headers=H)
        assert not r.json()["all_passed"]
    assert [lv["n"] for lv in r.json()["levels"]] == [1, 2, 3]
    assert c.post("/api/hint", json={"level": 3, "code": "x = 1"}, headers=H).status_code == 200
    c.post("/api/events", json={"problem_id": prob["id"], "events": [{"type": "run"}, {"type": "edit", "payload": {"delta": 3}}]}, headers=H)
    out = c.post("/api/submit", json={"code": prob["solution"]}, headers=H).json()
    assert out["all_passed"] and out["meter"]["filled"] == 2     # assisted: u stays 2
    for _ in range(3):
        last = solve(c, code)
    assert last["gate_open"]
    with SessionLocal() as db:
        assert replay(db, ARM_MAP) == []


def test_replay_detects_a_tampered_cache(participant_factory, client_for):
    code = participant_factory("C")
    c = client_for(code)
    solve(c, code)
    with SessionLocal() as db:
        p = db.query(Participant).filter_by(code=code).one()
        row = db.query(ConceptStateRow).filter_by(participant_id=p.id).first()
        row.u += 5
        db.commit()
        diffs = replay(db, ARM_MAP)
        assert any(code in d and ".u:" in d for d in diffs)
        row.u -= 5
        db.commit()


def test_events_table_is_append_only_in_the_database():
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO events (participant_id, server_ts, type, payload_json) "
                          "SELECT id, CURRENT_TIMESTAMP, 'probe', '{}' FROM participants LIMIT 1"))
    with pytest.raises(Exception):
        with engine.begin() as conn:
            conn.execute(text("UPDATE events SET type = 'tampered' WHERE type = 'probe'"))
    with pytest.raises(Exception):
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM events WHERE type = 'probe'"))


def test_pool_exhaustion_forces_the_gate_advances_and_replays(participant_factory, client_for):
    code = participant_factory("C")
    c = client_for(code)
    c.get("/practice")
    first = current_problem(code)["concept"]
    for _ in range(8):                  # help on every problem: u stays 0, the gate never opens
        solve(c, code, hint_level=1)
    assert current_problem(code)["concept"] != first     # advanced, never looped back
    with SessionLocal() as db:
        p = db.query(Participant).filter_by(code=code).one()
        row = db.query(ConceptStateRow).filter_by(participant_id=p.id, concept_id=first).one()
        assert row.gate_forced and row.gate_opened_at is None and row.u == 0
        assert replay(db, ARM_MAP) == []
