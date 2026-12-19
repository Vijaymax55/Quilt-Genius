"""Spec §2 / Phase 4: arms differ only inside the help panel; availability is enforced server-side."""
import re

import pytest

from app import practice
from tests.conftest import H, solve


@pytest.fixture
def fixed_order(monkeypatch):
    monkeypatch.setattr(practice, "problem_order", lambda p, c: sorted(c["problem_ids"]))


def _outside_panel(html: str) -> str:
    html = re.sub(r'<aside id="help-panel".*?</aside>', "<aside/>", html, flags=re.S)
    return re.sub(r"\d{4}-\d{2}-\d{2}T[\d:.]+Z?", "<ts>", html)   # per-participant session start time


def test_rendered_pages_differ_only_inside_the_help_panel(participant_factory, client_for, fixed_order):
    pages = {}
    for letter in "ABCD":
        code = participant_factory(letter)
        c = client_for(code)
        solve(c, code)                         # u = 1: Arm C has already narrowed to L1-L3
        pages[letter] = c.get("/practice").text
    assert pages["B"] != pages["C"]            # the panels do differ...
    base = _outside_panel(pages["B"])
    for letter in "ACD":
        assert _outside_panel(pages[letter]) == base, f"arm {letter} differs outside the help panel"


def test_ui_never_names_conditions_or_padlocks(participant_factory, client_for):
    code = participant_factory("C")
    c = client_for(code)
    solve(c, code)
    html = c.get("/practice").text.lower()
    for pattern in (r"fading", r"\bcondition\b", r"\barm\b", r"locked", r"padlock", r"reduced", r"withdrawn",
                    r"unavailable", r"other learners", r"\brank\b", "\U0001f512"):
        assert not re.search(pattern, html), pattern


def test_closed_levels_are_refused_by_the_server(participant_factory, client_for, fixed_order):
    code = participant_factory("C")
    c = client_for(code)
    solve(c, code)                              # u = 1 -> L4 no longer exists
    c.get("/practice")
    r = c.post("/api/hint", json={"level": 4, "code": "", "self_explanation": "it is like mine because"}, headers=H)
    assert r.status_code == 403
    assert c.post("/api/hint", json={"level": 3, "code": ""}, headers=H).status_code == 200


def test_l4_requires_a_self_explanation(participant_factory, client_for):
    code = participant_factory("B")
    c = client_for(code)
    c.get("/practice")
    assert c.post("/api/hint/preview", json={}, headers=H).status_code == 200
    assert c.post("/api/hint", json={"level": 4, "code": ""}, headers=H).status_code == 422
    r = c.post("/api/hint", json={"level": 4, "code": "", "self_explanation": "Both total a list of numbers."}, headers=H)
    assert r.status_code == 200 and "example_solution" in r.json()


def test_channels_are_exclusive(participant_factory, client_for):
    b = participant_factory("B")
    cb = client_for(b)
    cb.get("/practice")
    assert cb.post("/api/chat", json={"message": "hi", "code": ""}, headers=H).status_code == 403
    a = participant_factory("A")
    ca = client_for(a)
    ca.get("/practice")
    assert ca.post("/api/hint", json={"level": 1, "code": ""}, headers=H).status_code == 403
    r = ca.post("/api/chat", json={"message": "how do I start?", "code": ""}, headers=H)
    assert r.status_code == 200 and r.json()["reply"]
    d = participant_factory("D")
    cd = client_for(d)
    cd.get("/practice")
    assert cd.post("/api/hint", json={"level": 1, "code": ""}, headers=H).status_code == 403
    assert cd.post("/api/chat", json={"message": "hi", "code": ""}, headers=H).status_code == 403


def test_unassigned_participant_cannot_practise(participant_factory, client_for):
    code = participant_factory(None)
    c = client_for(code)
    r = c.get("/practice", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/journey"


def test_journey_and_gamification_are_identical_across_arms(participant_factory, client_for, fixed_order):
    """Named levels and visible progression are the whole of the gamification, and every arm sees the same."""
    pages = {}
    for letter in "ABCD":
        code = participant_factory(letter)
        c = client_for(code)
        solve(c, code)
        pages[letter] = c.get("/journey").text
    assert "Level 1 · Foundations" in pages["A"] and "YOU ARE HERE" in pages["A"]
    assert len({_outside_panel(p) for p in pages.values()}) == 1
    low = pages["C"].lower()
    for pattern in (r"\bpoints?\b", r"\bxp\b", r"streak", r"badge", r"leaderboard", r"locked", r"padlock", r"\brank\b"):
        assert not re.search(pattern, low), pattern
