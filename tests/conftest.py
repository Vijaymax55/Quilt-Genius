"""Test environment: a throwaway SQLite database migrated with Alembic, a test arm map,
and the offline stub LLM. Environment is set BEFORE any app import."""
import csv
import json
import os
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="quilt-test-"))
os.environ.update({
    "QUILT_ENV": "dev",
    "QUILT_DATABASE_URL": f"sqlite:///{TMP / 'test.db'}",
    "QUILT_ARM_MAP": str(TMP / "arm_map.json"),
    "QUILT_LLM_PROVIDER": "stub",
    "QUILT_GATE_RULE": "yoked",
    "QUILT_L1_FLOOR": "true",
    "QUILT_RATER_TOKEN": "test-rater",
})
(TMP / "arm_map.json").write_text(json.dumps({"P1": "A", "P2": "B", "P3": "C", "P4": "D"}))
sys.path.insert(0, str(ROOT))
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True,
               env={**os.environ}, capture_output=True)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import llm  # noqa: E402
from app.db import SessionLocal, now  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Assessment, Participant, SelfReport  # noqa: E402
from scripts.enrol import enrol  # noqa: E402
from scripts.import_assignments import import_file  # noqa: E402

ARM_CODE = {"A": "P1", "B": "P2", "C": "P3", "D": "P4"}
H = {"X-Quilt": "1"}


@pytest.fixture(autouse=True)
def _stub_provider():
    llm.set_provider(llm.StubProvider())
    yield
    llm.set_provider(None)


def make_participant(letter: str | None, *, pretest_done: bool = True) -> str:
    """Enrol a participant, record consent and a finished pre-test, and import an allocation
    for the given policy letter through the same sealed-file path the trial uses."""
    with SessionLocal() as db:
        code = enrol(1, db)[0]
        p = db.query(Participant).filter_by(code=code).one()
        p.consented_at = now()
        if pretest_done:
            t = now()
            db.add(Assessment(participant_id=p.id, kind="pre", form_id="F1", started_at=t,
                              deadline_at=t + timedelta(minutes=30), submitted_at=t, max_score=24,
                              auto_score=3, final_score=3, predicted_score=5, postdicted_score=4))
            db.add(SelfReport(participant_id=p.id, instrument="_done", wave="pre", item_key="_done", value=1))
        db.commit()
    if letter:
        path = TMP / f"alloc-{code}.csv"
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["code", "arm_code", "block_id", "stratum", "allocated_at"])
            w.writerow([code, ARM_CODE[letter], "test-001", "low", "2026-11-30T00:00:00"])
        n, problems = import_file(str(path))
        assert n == 1 and not problems, problems
    return code


def login(code: str) -> TestClient:
    c = TestClient(app)
    c.__enter__()
    r = c.post("/login", data={"code": code}, follow_redirects=False)
    assert r.status_code == 303
    return c


@pytest.fixture
def participant_factory():
    return make_participant


@pytest.fixture
def client_for():
    return login


def current_problem(code: str) -> dict:
    """The problem the server currently has open for this participant (content dict)."""
    from app.content import get_content
    from app.models import ConceptStateRow
    with SessionLocal() as db:
        p = db.query(Participant).filter_by(code=code).one()
        rows = db.query(ConceptStateRow).filter_by(participant_id=p.id).all()
        row = next(r for r in rows if r.gate_opened_at is None and not r.gate_forced)
        return get_content().problems[row.current_problem_id]


def solve(client, code: str, *, hint_level: int | None = None) -> dict:
    """Open the current problem, optionally take a hint, submit the reference solution."""
    assert client.get("/practice").status_code == 200
    prob = current_problem(code)
    if hint_level:
        r = client.post("/api/hint", json={"level": hint_level, "code": prob.get("starter", "")}, headers=H)
        assert r.status_code == 200, r.text
    r = client.post("/api/submit", json={"code": prob["solution"]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["all_passed"], r.json()
    return r.json()
