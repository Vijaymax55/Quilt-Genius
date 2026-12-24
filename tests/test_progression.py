"""Moving through a concept: 3 in a row solved alone, or 6 solved in all, always at the learner's level."""
import re

from sqlalchemy import select

from app.core.content import get_content
from app.core.db import SessionLocal
from app.core.models import Decision, DifficultyUpdate, Learner
from app.learning import adaptive
from conftest import H, answer, client_for, make_learner, serve


def _next(c, lid):
    """The next practice question on the current concept, answering explanation checks on the way."""
    while True:
        ctx, it = serve(c, lid)
        if ctx == "practice":
            return it
        answer(c, it, True)


def _level(lid, topic):
    with SessionLocal() as db:
        return next(d.output_json["level"] for d in db.scalars(select(Decision).where(Decision.learner_id == lid, Decision.kind == "topic_level"))
                    if d.inputs_json["topic"] == topic)


def test_three_alone_at_one_level_passes_the_concept():
    lid = make_learner("B")
    c = client_for(lid)
    served = []
    for _ in range(3):
        it = _next(c, lid)
        served.append(it)
        r = answer(c, it, True)
    assert len({i["topic"] for i in served}) == 1 and {i["difficulty"] for i in served} == {1}   # a newcomer starts at the easiest level
    assert len({i["id"] for i in served}) == 3 and "topic_advanced" in r["events"]
    assert _next(c, lid)["topic"] != served[0]["topic"]


def test_struggling_brings_more_of_the_same_level_until_three_in_a_row():
    lid = make_learner("B")
    c = client_for(lid)
    first = _next(c, lid)
    topic = first["topic"]
    answer(c, first, True)
    answer(c, _next(c, lid), True)
    missed = _next(c, lid)
    answer(c, missed, False)                                       # the third one goes wrong
    c.post("/api/move-on", headers=H, json={"item_id": missed["id"]})
    for i in range(3):
        it = _next(c, lid)
        assert it["topic"] == topic and it["difficulty"] == _level(lid, topic), i
        r = answer(c, it, True)
        assert ("topic_advanced" in r["events"]) == (i == 2)
    assert _next(c, lid)["topic"] != topic


def test_six_solved_with_mistakes_and_help_also_passes():
    lid = make_learner("B")
    c = client_for(lid)
    topic = None
    for i in range(6):
        it = _next(c, lid)
        topic = topic or it["topic"]
        assert it["topic"] == topic
        assert answer(c, it, False)["help"]["step"] == 1           # a miss each time: never three in a row alone
        r = answer(c, it, True)
        assert ("topic_advanced" in r["events"]) == (i == 5)
    assert _next(c, lid)["topic"] != topic


def test_help_steps_follow_each_miss_and_start_again_when_a_question_returns():
    lid = make_learner("B")
    c = client_for(lid)
    it = _next(c, lid)
    kinds = [answer(c, it, False)["help"]["kind"] for _ in range(4)]
    assert kinds == ["nudge", "direction", "answer_in_words", "answer_in_words"]
    answer(c, it, True)
    with SessionLocal() as db:
        l = db.get(Learner, lid)
        adaptive.decision(db, lid, "next_item", {}, {"item": it["id"]})
        l.current_item_id = "practice:" + it["id"]
        db.commit()
    assert c.post("/api/assist", headers=H, json={"item_id": it["id"]}).json()["kind"] == "nudge"


def test_a_stronger_learner_gets_harder_questions_and_level_stays_put():
    c = get_content()
    topic = "m1_types"
    pool = c.practice_items(topic)
    levels = {}
    for ability in (-0.4, 1.1, 3.0):
        lid = make_learner("B")
        with SessionLocal() as db:
            db.add(DifficultyUpdate(learner_id=lid, item_id="x", attempt_id=0, solved_alone=True, expected=.5, ability=ability, difficulty=0, answers_counted=0))
            db.commit()
            l = db.get(Learner, lid)
            levels[ability] = adaptive.topic_level(db, l, topic, pool, adaptive.difficulties(db, pool))
            db.add(DifficultyUpdate(learner_id=lid, item_id="x", attempt_id=0, solved_alone=False, expected=.5, ability=-3, difficulty=0, answers_counted=0))
            db.commit()
            assert adaptive.topic_level(db, l, topic, pool, adaptive.difficulties(db, pool)) == levels[ability]
    assert levels[-0.4] == 1 and levels[1.1] == 2 and levels[3.0] >= 2


def test_difficulty_is_learned_from_people_not_test_accounts():
    item = get_content().items["m1.var.02"]
    lid = make_learner("B")
    with SessionLocal() as db:
        l = db.get(Learner, lid)
        start = adaptive.difficulties(db, [item])[item["id"]]
        adaptive.learn_difficulty(db, l, item, 0, False)
        db.flush()
        assert adaptive.difficulties(db, [item])[item["id"]] == start and adaptive.ability(db, lid) < adaptive.START_ABILITY
        l.email = "person@difficulty-mail.com"
        for _ in range(40):
            adaptive.learn_difficulty(db, l, item, 0, False)
            db.flush()
        d, n = adaptive.difficulties(db, [item])[item["id"]]
        assert n == 40 and d > start[0] and adaptive.level_of(item, d, n) >= item["difficulty"]
        db.rollback()


def test_the_learner_is_never_shown_the_rule():
    lid = make_learner("B")
    c = client_for(lid)
    it = _next(c, lid)
    answer(c, it, True)
    html = c.get("/learn").text
    assert not re.search(r"in a row|to master|streak|difficulty|level \d", re.sub(r"<script.*?</script>", "", html, flags=re.S), re.I)
    page = re.search(r'<script id="page-data" type="application/json">(.*?)</script>', html, re.S).group(1)
    assert "difficulty" not in page and "hints" not in page
    assert 'id="lesson"' in html                                    # the idea is on the same screen


def test_input_questions_run_with_typed_answers():
    from app.learning.grading import grade
    it = get_content().items["m1.input.08"]
    assert grade(it["solution"], it["tests"]).all_passed
    assert not grade('print("Items: 36")', it["tests"]).all_passed
    curriculum = client_for(make_learner("B")).get("/curriculum").text
    c = get_content()
    assert all(t["title"].replace("&", "&amp;") in curriculum for t in c.topics.values()) and f"{len(c.modules)} modules" in curriculum
