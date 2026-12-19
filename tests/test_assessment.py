"""Assessment lifecycle: calibration before/after, server-side scoring, proctoring, blinded rating."""
from app.db import SessionLocal
from app.models import Assessment, AssessmentItem, Participant, Rating
from tests.conftest import H


def test_pretest_flow_end_to_end_and_blinded_rating(participant_factory, client_for):
    code = participant_factory(None, pretest_done=False)
    c = client_for(code)
    assert c.get("/", follow_redirects=False).headers["location"] == "/assess/pre"
    assert "what do you think you" in c.get("/assess/pre").text
    assert c.post("/assess/pre/start", data={"predicted": 12}, follow_redirects=False).headers["location"] == "/assess/pre/test"
    page = c.get("/assess/pre/test").text
    assert page.count('class="assess-item"') == 8
    from app.content import get_content
    with SessionLocal() as db:
        pid = db.query(Participant).filter_by(code=code).one().id
        a = db.query(Assessment).filter_by(participant_id=pid, kind="pre").one()
        first = db.query(AssessmentItem).filter_by(assessment_id=a.id, position=1).one()
        solution = get_content().items[first.item_id]["solution"]
    assert c.post("/assess/api/save", json={"position": 1, "code": solution, "seconds": 30}, headers=H).json()["saved"]
    c.post("/assess/api/telemetry", json={"events": [{"type": "window_blur"}, {"type": "window_focus", "payload": {"blur_ms": 90000}},
                                                     {"type": "paste", "payload": {"size": 400}}]}, headers=H)
    c.post("/assess/pre/finish", follow_redirects=False)
    assert "what do you think you scored" in c.get("/assess/pre").text
    c.post("/assess/pre/postdict", data={"postdicted": 6}, follow_redirects=False)
    with SessionLocal() as db:
        a = db.query(Assessment).filter_by(participant_id=pid, kind="pre").one()
        assert a.auto_score == 3.0 and a.max_score == 24
        assert (a.predicted_score, a.postdicted_score) == (12, 6)
        assert a.flagged and a.blur_seconds >= 90 and a.paste_count == 1   # flagged, never excluded
    # survey, then waiting for allocation
    assert c.get("/", follow_redirects=False).headers["location"] == "/survey/pre"

    r = client_for.__wrapped__ if hasattr(client_for, "__wrapped__") else None  # noqa: F841
    from fastapi.testclient import TestClient
    from app.main import app
    rater = TestClient(app)
    assert rater.post("/rate/login", data={"token": "wrong", "handle": "r1"}).status_code == 200
    rater.post("/rate/login", data={"token": "test-rater", "handle": "r1"}, follow_redirects=False)
    page = rater.get("/rate").text
    assert code not in page and "P1" not in page and "P2" not in page    # de-identified
    row_id = int(page.split('name="row_id" value="')[1].split('"')[0])
    rater.post("/rate", data={"row_id": row_id, "points": 2}, follow_redirects=False)
    with SessionLocal() as db:
        assert db.query(Rating).filter_by(assessment_item_id=row_id, rater="r1").count() == 1


def test_untouched_starter_code_earns_no_credit():
    """A stub like `def f(): pass` returns None, which can satisfy a 'returns None' check: it must still score 0."""
    from app.assess.routes import _finish
    from app.content import get_content
    from app.db import now
    from datetime import timedelta
    code = __import__("tests.conftest", fromlist=["make_participant"]).make_participant(None, pretest_done=False)
    with SessionLocal() as db:
        p = db.query(Participant).filter_by(code=code).one()
        t = now()
        a = Assessment(participant_id=p.id, kind="pre", form_id="F2", started_at=t, deadline_at=t + timedelta(minutes=30), max_score=3)
        db.add(a)
        db.flush()
        item = get_content().items["F2.08"]          # def price(text): pass  -> None satisfies one check
        db.add(AssessmentItem(assessment_id=a.id, item_id="F2.08", position=1, code_text=item["starter"], tests_total=3))
        db.flush()
        _finish(db, a)
        assert a.auto_score == 0
        db.rollback()
