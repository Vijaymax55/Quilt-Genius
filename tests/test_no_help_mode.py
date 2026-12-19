"""Spec §9 / Phase 5: help cannot be reached in assessment mode by URL, keyboard, console or API."""
import re
from pathlib import Path

from app.db import SessionLocal
from app.models import Assessment, Participant
from tests.conftest import H

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "js"


def _in_assessment(participant_factory, client_for):
    code = participant_factory("B")
    c = client_for(code)
    assert c.get("/practice").status_code == 200       # practice works before the test
    with SessionLocal() as db:                         # make the immediate post-test due and start it
        p = db.query(Participant).filter_by(code=code).one()
        db.query(Assessment).filter_by(participant_id=p.id, kind="pre").one()
    from app.assess import routes
    routes_available = routes.available_kind
    routes.available_kind = lambda db, p: "immediate"
    try:
        r = c.post("/assess/immediate/start", data={"predicted": 10}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/assess/immediate/test"
    finally:
        routes.available_kind = routes_available
    return code, c


def test_help_apis_refuse_while_a_test_is_open(participant_factory, client_for):
    code, c = _in_assessment(participant_factory, client_for)
    for path, body in [("/api/hint", {"level": 1, "code": ""}), ("/api/hint/preview", {}),
                       ("/api/chat", {"message": "help", "code": ""}), ("/api/submit", {"code": "x=1"})]:
        r = c.post(path, json=body, headers=H)
        assert r.status_code == 403, (path, r.status_code, r.text)


def test_practice_page_redirects_into_the_test(participant_factory, client_for):
    _, c = _in_assessment(participant_factory, client_for)
    r = c.get("/practice", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/assess/")


def test_assessment_page_has_no_help_surface(participant_factory, client_for):
    _, c = _in_assessment(participant_factory, client_for)
    html = c.get("/assess/immediate/test").text
    for banned in ("help-panel", "help-toggle", "/api/hint", "/api/chat", "docs.python.org", "pyworker", "practice.js"):
        assert banned not in html, banned
    js = (STATIC / "assess.js").read_text() + (STATIC / "common.js").read_text()
    assert not re.search(r"/api/(hint|chat)|autocomplet|lint", js)


def test_run_in_assessment_returns_only_a_count(participant_factory, client_for):
    _, c = _in_assessment(participant_factory, client_for)
    r = c.post("/assess/api/run", json={"position": 1, "code": "x = 1"}, headers=H)
    assert r.status_code == 200 and set(r.json()) == {"passed", "total"}


def test_console_cannot_fake_server_events(participant_factory, client_for):
    code = participant_factory("C")
    c = client_for(code)
    c.get("/practice")
    r = c.post("/api/events", json={"events": [{"type": "pass"}, {"type": "hint_request"}, {"type": "gate_opened"}]}, headers=H)
    assert r.json()["accepted"] == 0


def test_json_apis_require_the_quilt_header(participant_factory, client_for):
    code = participant_factory("B")
    c = client_for(code)
    c.get("/practice")
    assert c.post("/api/hint", json={"level": 1, "code": ""}).status_code == 403
