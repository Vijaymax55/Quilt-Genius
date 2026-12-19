"""Spec §7 / Phase 2: the guardrail rejects solution-leaking generations and downgrades to L2."""
from app import llm
from app.content import get_content
from app.db import SessionLocal
from app.hints import contains_code, l4_leaks, leak_reason
from app.models import Event, Hint, Participant
from tests.conftest import H, current_problem


class Planted(llm.Provider):
    name = "planted"

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0

    def generate(self, level, problem, code, **kw):
        self.calls += 1
        r = self.replies[min(self.calls - 1, len(self.replies) - 1)]
        if r is None:
            raise llm.ProviderError("timeout")
        return r(problem) if callable(r) else r, 0


def _fresh_code() -> str:
    """Unique learner code: the L3 cache is shared across learners by design, so tests must not collide."""
    import uuid
    return f"v_{uuid.uuid4().hex[:8]} = 1"


def _open(participant_factory, client_for, letter="B"):
    code = participant_factory(letter)
    c = client_for(code)
    c.get("/practice")
    return code, c, current_problem(code)


def test_planted_leak_is_rejected_regenerated_then_downgraded_to_reviewed_l2(participant_factory, client_for):
    leak = lambda p: "Here you go:\n```python\n" + p["solution"] + "```"
    prov = Planted([leak, leak])
    llm.set_provider(prov)
    code, c, prob = _open(participant_factory, client_for)
    r = c.post("/api/hint", json={"level": 3, "code": _fresh_code()}, headers=H)
    assert r.status_code == 200
    assert r.json()["text"] == prob["hints"]["l2"]          # silently the reviewed L2 text
    assert prob["solution"].strip() not in r.json()["text"]
    assert prov.calls == 2
    with SessionLocal() as db:
        pid = db.query(Participant).filter_by(code=code).one().id
        h = db.query(Hint).order_by(Hint.id.desc()).first()
        assert (h.filter_triggered, h.regenerated, h.downgraded_to) == (True, True, 2)
        rejected = db.query(Event).filter_by(participant_id=pid, type="filter_triggered").all()
        assert len(rejected) == 2 and all(e.payload_json["rejected_text"] for e in rejected)


def test_a_clean_second_generation_is_served_after_one_rejection(participant_factory, client_for):
    prov = Planted([lambda p: "```\n" + p["solution"] + "```", "Look at line 2: the loop stops one item early."])
    llm.set_provider(prov)
    _, c, prob = _open(participant_factory, client_for)
    r = c.post("/api/hint", json={"level": 3, "code": _fresh_code()}, headers=H)
    assert r.json()["text"] == "Look at line 2: the loop stops one item early."


def test_provider_failure_serves_reviewed_l2_and_logs_it(participant_factory, client_for):
    llm.set_provider(Planted([None]))
    code, c, prob = _open(participant_factory, client_for)
    r = c.post("/api/hint", json={"level": 3, "code": _fresh_code()}, headers=H)
    assert r.status_code == 200 and r.json()["text"] == prob["hints"]["l2"]
    with SessionLocal() as db:
        pid = db.query(Participant).filter_by(code=code).one().id
        assert db.query(Event).filter_by(participant_id=pid, type="provider_failed").count() == 1


def test_l3_is_cached_on_normalised_code(participant_factory, client_for):
    prov = Planted(["Look at line 1: a name is used before it exists."])
    llm.set_provider(prov)
    _, c, prob = _open(participant_factory, client_for)
    name = _fresh_code().split()[0]
    c.post("/api/hint", json={"level": 3, "code": f"{name} = 1  # first"}, headers=H)
    c.post("/api/hint", json={"level": 3, "code": f"{name}   =   1"}, headers=H)   # same code once normalised
    assert prov.calls == 1


def test_filter_catches_single_statements_inline_code_and_renamed_variables():
    sol = "total = 0\nfor amount in sales:\n    total = total + amount\n"
    assert leak_reason("Try `total = total + amount` on line 3.", sol) == "matches_solution_structure"
    assert leak_reason("Write `s = s + x` inside the loop.", sol) == "matches_solution_structure"  # names normalised
    assert leak_reason("for amount in sales:", sol) == "matches_solution_structure"             # a loop header
    assert leak_reason("```\na = 1\nb = 2\n```", sol) == "multi_line_code_block"
    assert leak_reason("Look at line 3: the running value is replaced rather than grown.", sol) is None


def test_no_reviewed_level_ever_contains_the_current_solution():
    for p in get_content().problems.values():
        assert not contains_code(p["hints"]["l1"]), p["id"]
        assert not contains_code(p["hints"]["l2"]), p["id"]
        assert leak_reason(p["hints"]["l1"] + "\n" + p["hints"]["l2"], p["solution"]) is None, p["id"]
        assert l4_leaks(p["hints"]["l4"]["solution"], p["solution"]) is None, p["id"]
        assert p["solution"].strip() not in p["hints"]["l4"]["solution"], p["id"]
