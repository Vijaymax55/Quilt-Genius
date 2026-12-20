"""Test environment: throwaway SQLite migrated with Alembic, stub LLM, test mode. Env set BEFORE app import."""
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="quilt-v2-test-"))
os.environ.update({"QUILT_ENV": "test", "QUILT_DATABASE_URL": f"sqlite:///{TMP / 'test.db'}", "QUILT_LLM_PROVIDER": "stub",
                   "OPENAI_API_KEY": "", "QUILT_SECRET_KEY": "test-secret", "QUILT_EMAIL_BACKEND": "console"})
sys.path.insert(0, str(ROOT))
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True, env={**os.environ}, capture_output=True)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.accounts import auth  # noqa: E402
from app.core.content import get_content  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.core.models import Learner  # noqa: E402

H = {"X-Quilt": "1"}
PW = "a-long-test-password"


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


def make_learner(arm="B", species="cat", name="Pip", entry="M0") -> int:
    with SessionLocal() as db:
        l = auth.create_learner(db, f"{uuid.uuid4().hex[:10]}@test.quilt", PW)
        auth.join_study(db, l, "127.0.0.1")   # fixture learners are study participants
        l.profile_json = {"prior_programming": "none", "ai_use_frequency": "weekly"}
        l.arm, l.pet_species, l.pet_name, l.onboarding_step, l.entry_module = arm, species, name, 7, entry
        db.commit()
        return l.id


def client_for(lid: int) -> TestClient:
    c = TestClient(app)
    with SessionLocal() as db:
        email = db.get(Learner, lid).email
    r = c.post("/login", data={"email": email, "password": PW}, follow_redirects=False)
    assert r.status_code == 303
    return c


def current(lid: int) -> tuple[str, str]:
    with SessionLocal() as db:
        cur = db.get(Learner, lid).current_item_id
        return tuple(cur.split(":", 1)) if cur else (None, None)


def right_answer(item: dict) -> dict:
    t = item["type"]
    if t == "predict_output":
        return {"text": item["answer"]}
    if t == "trace_state":
        return {"cells": dict(item["trace"]["vars"])}
    if t in ("write_code", "fix_defect"):
        return {"code": item["solution"]}
    if t in ("explain_plain",):
        return {"text": item["model_answer"]}
    if t == "find_defect":
        return {"line": item["defect_line"], "text": item["model_answer"]}
    if t == "choose_shape":
        return {"choice": item["answer"], "text": item["model_answer"]}
    raise ValueError(t)


def wrong_answer(item: dict) -> dict:
    t = item["type"]
    if t in ("predict_output", "explain_plain"):
        return {"text": "no idea"}
    if t == "trace_state":
        return {"cells": {k: "0" for k in item["trace"]["vars"]}}
    if t in ("write_code", "fix_defect"):
        return {"code": "x = 1\n"}
    if t == "find_defect":
        return {"line": 99, "text": "?"}
    if t == "choose_shape":
        return {"choice": 1 - item["answer"], "text": "?"}
    raise ValueError(t)


def serve(c: TestClient, lid: int) -> tuple[str, dict]:
    r = c.get("/learn", follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    ctx, iid = current(lid)
    return ctx, (get_content().items[iid] if iid else None)


def answer(c: TestClient, item: dict, correct: bool, tele: dict | None = None) -> dict:
    r = c.post("/api/submit", headers=H, json={"item_id": item["id"], "answer": right_answer(item) if correct else wrong_answer(item),
                                               "telemetry": tele or {"first_keystroke_ms": 1200, "edit_count": 5, "runs": 1,
                                                                     "active_ms": 30000, "idle_ms": 0, "paste_count": 0}})
    assert r.status_code == 200, r.text
    return r.json()
