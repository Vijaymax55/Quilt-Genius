"""The fading engine: one pure function, `apply(state, event, rules) -> state`.

No I/O, no clock, no randomness. The server calls `apply` on every event it
stores; scripts/replay.py calls it on the stored event log and must arrive at
the identical state. If those ever disagree, the manipulation was not delivered.

Per learner, per concept:
  u  cumulative unassisted correct solves  -> controls which hint levels exist
  s  current unassisted-solve streak       -> controls the gate

A solve is UNASSISTED iff no help was taken on that problem between first open
and the passing submission. Edge cases, resolved deliberately:
  * Reopening a problem does NOT reset its assisted flag. The flag is per
    problem per learner and sticky once set (`assisted` below never shrinks).
  * A failed submission does not end the window; the window runs from first
    open to the first passing submission.
  * A hint requested and then dismissed unread still counts as assisted:
    availability is what is manipulated, so *taking* it is the event.
  * In the chat arm a chat prompt is taking help. Documentation links are not.
  * A mercy reopening marks the problem assisted even if no hint is then opened.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

MAX_LEVEL_BY_U = {0: 4, 1: 3, 2: 2}   # u >= 3 -> L1 (the L1 floor), or nothing if l1_floor is off
MERCY_FAILS = 3

# Events that change state. Everything else is ignored here.
INPUT_EVENTS = {"problem_open", "hint_request", "chat_prompt", "fail", "pass", "gate_forced"}


@dataclass(frozen=True)
class ConceptState:
    u: int = 0
    s: int = 0
    solved: int = 0                      # all correct solves, assisted or not (for "any_correct" gates)
    consecutive_fails: int = 0           # on the current problem
    current_problem_id: str | None = None
    mercy_open_for: str | None = None
    assisted: frozenset = field(default_factory=frozenset)  # problem ids where help was taken
    gate_open: bool = False
    gate_forced: bool = False
    level: int = 1                       # tutor mode: target difficulty within the topic (1 = easiest)


def _cap(st: ConceptState, rules) -> int:
    """Deepest level that exists for this learner, before any mercy reopening.
    Keyed on u only, and u never decreases, so narrowing is monotone."""
    if not rules.levels:
        return 0
    if not rules.fading:
        return max(rules.levels)
    return MAX_LEVEL_BY_U.get(st.u, 1 if rules.l1_floor else 0)


def max_level(st: ConceptState, rules) -> int:
    return _cap(st, rules)


def levels_available(st: ConceptState, rules) -> list[int]:
    cap = _cap(st, rules)
    if rules.fading and st.mercy_open_for is not None and st.mercy_open_for == st.current_problem_id:
        cap = min(cap + 1, 4)   # mercy: one level deeper, for that problem only
    return [lv for lv in rules.levels if lv <= cap]


def gate_met(st: ConceptState, rules) -> bool:
    if rules.gate == "any_correct":
        return st.solved >= rules.n
    return st.s >= rules.n      # "unassisted_streak"; "mastery" is decided in the pass branch


def next_level(level: int, difficulty: int, top: int, clean: bool, struggled: bool) -> int:
    """Tutor mode: difficulty follows accuracy. First-try, unaided -> one step up;
    help taken or 3+ failed submits -> one step down; anything in between -> stay."""
    base = max(level, difficulty)
    if clean:
        return min(base + 1, top)
    if struggled:
        return max(1, min(level, difficulty) - 1)
    return min(base, top)


def apply(st: ConceptState, etype: str, problem_id: str | None, rules, payload: dict | None = None) -> ConceptState:
    if etype == "problem_open":
        if problem_id != st.current_problem_id:
            st = replace(st, current_problem_id=problem_id, consecutive_fails=0)
        return st

    if etype in ("hint_request", "chat_prompt"):
        return replace(st, assisted=st.assisted | {problem_id})

    if etype == "fail":
        st = replace(st, consecutive_fails=st.consecutive_fails + 1)
        if (rules.fading
                and st.consecutive_fails >= MERCY_FAILS
                and max(levels_available(st, rules), default=0) <= 2
                and st.mercy_open_for is None):
            # Mercy fires. The caller sees mercy_open_for change and logs `mercy_fired`.
            st = replace(st, mercy_open_for=problem_id, assisted=st.assisted | {problem_id})
        return st

    if etype == "pass":
        assisted, fails = problem_id in st.assisted, st.consecutive_fails
        if assisted:
            st = replace(st, s=0, solved=st.solved + 1)
        else:
            st = replace(st, u=st.u + 1, s=st.s + 1, solved=st.solved + 1)
        st = replace(st, mercy_open_for=None, consecutive_fails=0)
        if getattr(rules, "adaptive", False):
            pl = payload or {}
            diff, top = int(pl.get("difficulty", 1)), int(pl.get("top", 1))
            st = replace(st, level=next_level(st.level, diff, top, clean=not assisted and fails == 0,
                                              struggled=assisted or fails >= MERCY_FAILS))
            if rules.gate == "mastery" and not st.gate_open and not assisted and diff >= top:
                st = replace(st, gate_open=True)   # mastered: a top-difficulty problem, unaided
        if not st.gate_open and rules.gate != "mastery" and gate_met(st, rules):
            st = replace(st, gate_open=True)   # caller logs `gate_opened`
        return st

    if etype == "gate_forced":                 # pool exhausted without the gate opening
        return replace(st, gate_forced=True)

    return st


def is_assisted(st: ConceptState, problem_id: str) -> bool:
    return problem_id in st.assisted


def meter(st: ConceptState, rules=None) -> dict:
    """Independence meter: capability gained, never help lost. Identical in every arm."""
    if st.gate_open:
        return {"filled": 4, "label": "You can do this one unaided."}
    if rules is not None and rules.gate == "mastery" and st.u >= 3:
        return {"filled": 3, "label": "Three solved alone. Beat a top-level problem unaided to master it."}
    u = st.u
    if u == 0:
        return {"filled": 0, "label": "Working with support"}
    if u == 1:
        return {"filled": 1, "label": "You solved one on your own"}
    if u == 2:
        return {"filled": 2, "label": "Two on your own — you're close"}
    return {"filled": 3, "label": "Three solved alone. Three in a row opens the next topic."}
