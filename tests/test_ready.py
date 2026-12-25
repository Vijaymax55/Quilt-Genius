"""Help written ahead of time: temporary, never shown before it is asked for, and never in anyone's way."""
import threading
import time

import pytest

from app.ai import llm, ready
from app.core.content import get_content
from app.core.db import SessionLocal
from app.core.events import telemetry
from app.core.models import Learner
from app.learning import fading, learn
from conftest import H, client_for, make_learner

IID = "m3.while.05"


def _wait(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def writer(monkeypatch):
    """A stand-in model that records which steps it wrote, and with what answer in view."""
    made = []

    def write(lid, item, step, pet, stop):
        made.append((lid, step, item.get("last_answer")))
        return f"written {step}"
    monkeypatch.setattr(ready, "settings_off", lambda: False)
    monkeypatch.setattr(llm, "prepared_step", write)
    return made


def _on(lid, iid=IID):
    with SessionLocal() as db:
        db.get(Learner, lid).current_item_id = "practice:" + iid
        db.commit()


def test_help_is_written_while_reading_and_shown_one_at_a_time(writer):
    lid = make_learner("B")
    _on(lid)
    c = client_for(lid)
    html = c.get("/learn").text
    assert _wait(lambda: len(ready._boxes[lid].texts) == 2)
    assert [s for _, s, _ in writer] == [1, 2] and "written 1" not in html
    got = [c.post("/api/assist", headers=H, json={"item_id": IID}).json()["text"] for _ in range(4)]
    assert got[:2] == ["written 1", "written 2"]
    assert got[2] == got[3] == fading.build(get_content().items[IID], 3)["text"]     # the answer is always the checked one
    assert not ready._boxes[lid].texts                                       # and nothing is kept once used


def test_a_wrong_answer_rewrites_the_rest_and_moving_on_clears_everything(writer):
    lid = make_learner("B")
    _on(lid)
    c = client_for(lid)
    c.get("/learn")
    assert _wait(lambda: len(ready._boxes[lid].texts) == 2)
    writer.clear()
    r = c.post("/api/submit", headers=H, json={"item_id": IID, "answer": {"code": "stock = 1"}, "telemetry": {}}).json()
    assert r["help"]["text"] == "written 1"
    assert _wait(lambda: len(writer) == 1) and writer == [(lid, 2, "stock = 1")]
    c.post("/api/move-on", headers=H, json={"item_id": IID})
    assert lid not in ready._boxes


def test_help_is_instant_when_nothing_is_ready_yet(monkeypatch):
    monkeypatch.setattr(ready, "settings_off", lambda: False)
    hold = threading.Event()
    monkeypatch.setattr(llm, "prepared_step", lambda *a, **k: hold.wait(3) and None)
    lid = make_learner("B")
    _on(lid)
    c = client_for(lid)
    c.get("/learn")
    t0 = time.monotonic()
    assert c.post("/api/assist", headers=H, json={"item_id": IID}).json()["text"] == fading.build(get_content().items[IID], 1)["text"]
    assert time.monotonic() - t0 < 1
    hold.set()


def test_memory_stays_small(writer, monkeypatch):
    monkeypatch.setattr(ready, "MOST_LEARNERS", 5)
    for lid in range(90000, 90020):
        ready.prepare(lid, get_content().items[IID], 1, "Pip")
    assert len(ready._boxes) <= 5
    for lid in range(90000, 90020):
        ready.forget(lid)


def test_poor_writing_is_never_kept(monkeypatch):
    it = get_content().items[IID]
    say = {}
    monkeypatch.setattr(llm, "_local_stream", lambda m, **k: llm.Completion(say["text"], "m", 1, 1, 1))
    lid = make_learner("B")
    real = llm.settings.llm_provider
    object.__setattr__(llm.settings, "llm_provider", "local")
    try:
        for bad in ("Use `while stock >= 3` here.", "I cannot provide the code.", "This note says to compare.", "Think about when the"):
            say["text"] = bad
            assert llm.prepared_step(lid, it, 1, "Pip", lambda: False) is None, bad
        say["text"] = "Think about when another order is still possible."
        assert llm.prepared_step(lid, it, 1, "Pip", lambda: False) == say["text"]
    finally:
        object.__setattr__(llm.settings, "llm_provider", real)


def test_a_slow_reply_never_blocks_other_learners(monkeypatch):
    started, finish = threading.Event(), threading.Event()

    def slow(*a, **k):
        started.set()
        finish.wait(5)
        raise llm.LLMUnavailable("timeout")
    monkeypatch.setattr(llm, "_call", slow)
    a, b = make_learner("B"), make_learner("B")
    _on(a)

    def chat():
        with SessionLocal() as db:
            l = db.get(Learner, a)
            learn.chat(db, l, learn.current_session(db, l), IID, "why is this?", "")
            db.commit()
    t = threading.Thread(target=chat)
    t.start()
    assert started.wait(5) and llm.learner_waiting()
    t0 = time.monotonic()
    with SessionLocal() as db:
        telemetry(db, b, "ui_click", {})
        db.commit()
    assert time.monotonic() - t0 < 1
    finish.set()
    t.join()
    assert not llm.learner_waiting()
