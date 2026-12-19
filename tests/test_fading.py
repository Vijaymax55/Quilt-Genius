"""Spec §4: the fading engine over synthetic event sequences. Pure function, no I/O."""
from app.fading import ConceptState, apply, gate_met, is_assisted, levels_available, max_level, meter
from app.policy import rules_for

C = rules_for("C", {"gate_rule": "yoked", "l1_floor": True})
B = rules_for("B", {"gate_rule": "yoked", "l1_floor": True})


def run(events, rules=C, st=None):
    st = st or ConceptState()
    for e in events:
        st = apply(st, e[0], e[1], rules)
    return st


def clean(pid):
    return [("problem_open", pid), ("pass", pid)]


def test_three_clean_solves_in_a_row_open_the_gate_and_narrow_help():
    st = ConceptState()
    seen = [levels_available(st, C)]
    for pid in ("p1", "p2", "p3"):
        st = run(clean(pid), st=st)
        seen.append(levels_available(st, C))
    assert (st.u, st.s, st.solved) == (3, 3, 3)
    assert st.gate_open
    assert seen == [[1, 2, 3, 4], [1, 2, 3], [1, 2], [1]]
    assert meter(st)["filled"] == 4


def test_clean_clean_assisted_clean_breaks_the_streak_but_keeps_u():
    st = run(clean("p1") + clean("p2") + [("problem_open", "p3"), ("hint_request", "p3"), ("pass", "p3")] + clean("p4"))
    assert st.u == 3          # three unassisted solves in total
    assert st.s == 1          # the assisted solve reset the streak
    assert not st.gate_open
    assert levels_available(st, C) == [1]   # monotone: the assisted solve restored nothing
    assert meter(st)["label"].startswith("Three solved alone")


def test_mercy_fires_after_three_fails_when_only_l1_l2_exist_and_the_solve_is_assisted():
    st = run(clean("p1") + clean("p2"))
    assert levels_available(st, C) == [1, 2]
    st = run([("problem_open", "p3"), ("fail", "p3"), ("fail", "p3")], st=st)
    assert st.mercy_open_for is None
    st = apply(st, "fail", "p3", C)
    assert st.mercy_open_for == "p3"
    assert levels_available(st, C) == [1, 2, 3]       # one level deeper, this problem only
    assert is_assisted(st, "p3")                      # assisted even before any hint is opened
    st = apply(st, "pass", "p3", C)
    assert (st.u, st.s) == (2, 0)
    assert st.mercy_open_for is None
    assert levels_available(st, C) == [1, 2]


def test_mercy_is_for_that_problem_only():
    st = run(clean("p1") + clean("p2") + [("problem_open", "p3")] + [("fail", "p3")] * 3)
    assert levels_available(st, C) == [1, 2, 3]
    st = apply(st, "problem_open", "p4", C)
    assert levels_available(st, C) == [1, 2]


def test_mercy_does_not_fire_while_l3_is_still_available():
    st = run([("problem_open", "p1")] + [("fail", "p1")] * 5)
    assert st.mercy_open_for is None
    assert levels_available(st, C) == [1, 2, 3, 4]


def test_u_at_least_three_with_streak_one_keeps_only_the_l1_floor():
    st = run(clean("p1") + [("problem_open", "p2"), ("hint_request", "p2"), ("pass", "p2")] + clean("p3") + clean("p4"))
    assert (st.u, st.s) == (3, 2)
    st = run([("problem_open", "p5"), ("hint_request", "p5"), ("pass", "p5")] + clean("p6"), st=st)
    assert (st.u, st.s) == (4, 1)
    assert levels_available(st, C) == [1]
    assert max_level(st, C) == 1
    no_floor = rules_for("C", {"gate_rule": "yoked", "l1_floor": False})
    assert levels_available(st, no_floor) == []        # the protocol's literal trap state, kept only as a switch


def test_pool_exhaustion_forces_the_gate_and_marks_not_mastered():
    st = run(clean("p1") + [("problem_open", "p2"), ("hint_request", "p2"), ("pass", "p2")])
    st = apply(st, "gate_forced", None, C)
    assert st.gate_forced and not st.gate_open


def test_hint_after_two_failed_submissions_makes_the_solve_assisted():
    st = run([("problem_open", "p1"), ("fail", "p1"), ("fail", "p1"), ("hint_request", "p1")])
    assert st.mercy_open_for is None and st.consecutive_fails == 2
    st = apply(st, "pass", "p1", C)
    assert (st.u, st.s, st.solved) == (0, 0, 1)
    assert st.consecutive_fails == 0


def test_reopening_a_problem_does_not_reset_its_assisted_flag():
    st = run([("problem_open", "p1"), ("hint_request", "p1"), ("problem_open", "p2"), ("problem_open", "p1"), ("pass", "p1")])
    assert (st.u, st.s) == (0, 0)


def test_failed_submission_does_not_end_the_window():
    st = run([("problem_open", "p1"), ("fail", "p1"), ("pass", "p1")])
    assert (st.u, st.s) == (1, 1)


def test_constrained_arm_never_narrows_and_yoked_gate_needs_the_streak():
    st = run(clean("p1") + clean("p2") + clean("p3") + clean("p4"), rules=B)
    assert levels_available(st, B) == [1, 2, 3, 4]
    st2 = run(clean("p1") + [("problem_open", "p2"), ("hint_request", "p2"), ("pass", "p2")] + clean("p3"), rules=B)
    assert not gate_met(st2, B)


def test_as_protocol_gate_lets_the_constrained_arm_advance_on_any_three_correct():
    b = rules_for("B", {"gate_rule": "as_protocol", "l1_floor": True})
    c = rules_for("C", {"gate_rule": "as_protocol", "l1_floor": True})
    seq = [("problem_open", "p1"), ("hint_request", "p1"), ("pass", "p1")] + clean("p2") + clean("p3")
    assert run(seq, rules=b).gate_open
    assert not run(seq, rules=c).gate_open


def test_chat_prompt_counts_as_help_for_the_chat_arm():
    a = rules_for("A")
    st = run([("problem_open", "p1"), ("chat_prompt", "p1"), ("pass", "p1")], rules=a)
    assert (st.u, st.solved) == (0, 1)
    assert levels_available(st, a) == []
