"""THE MANIPULATION. The four assistance policies, as one declarative config.

Every arm runs the same code path; this table is the only place arms differ.
Arm letters (A-D) never reach the database, the UI or the export: participants
carry a neutral code (P1-P4), mapped to a letter by a sealed file outside the app.
"""
import json
import os
from dataclasses import dataclass

POLICIES = {
    "A": {"channel": "chat",   "levels": None,         "fading": False, "gate": "any_correct", "n": 3},
    "B": {"channel": "ladder", "levels": [1, 2, 3, 4], "fading": False, "gate": "GATE_RULE",   "n": 3},
    "C": {"channel": "ladder", "levels": [1, 2, 3, 4], "fading": True,  "gate": "GATE_RULE",   "n": 3},
    "D": {"channel": "docs",   "levels": None,         "fading": False, "gate": "any_correct", "n": 3},
}

# Open decisions (spec §14), built as switches. Defaults are the specified ones.
SWITCHES = {
    "gate_rule":             os.getenv("QUILT_GATE_RULE", "yoked"),  # "yoked" | "as_protocol"
    "problems_per_concept":  int(os.getenv("QUILT_PROBLEMS_PER_CONCEPT", "8")),
    "l1_floor":              os.getenv("QUILT_L1_FLOOR", "true").lower() == "true",
    "idle_salience_seconds": int(os.getenv("QUILT_IDLE_SALIENCE_SECONDS", "20")),
}

# GATE_RULE resolution: "yoked" -> B and C both need s >= n; "as_protocol" -> B needs n correct.
_GATE_RULE = {"yoked": {"B": "unassisted_streak", "C": "unassisted_streak"},
              "as_protocol": {"B": "any_correct", "C": "unassisted_streak"}}


@dataclass(frozen=True)
class Rules:
    """What the fading engine needs to know about one arm. Pure data."""
    channel: str
    levels: tuple[int, ...]
    fading: bool
    gate: str          # "any_correct" | "unassisted_streak" | "mastery" (tutor mode)
    n: int
    l1_floor: bool
    adaptive: bool = False   # tutor mode only: difficulty follows accuracy


# Tutor mode (not part of the trial): everyone gets the fading ladder, difficulty adapts to
# accuracy, and a topic is mastered by solving a top-difficulty problem without help.
def tutor_rules(switches: dict | None = None) -> Rules:
    sw = {**SWITCHES, **(switches or {})}
    return Rules("ladder", (1, 2, 3, 4), True, "mastery", 1, sw["l1_floor"], adaptive=True)


def rules_for(letter: str, switches: dict | None = None) -> Rules:
    sw = {**SWITCHES, **(switches or {})}
    p = POLICIES[letter]
    gate = _GATE_RULE[sw["gate_rule"]][letter] if p["gate"] == "GATE_RULE" else p["gate"]
    return Rules(p["channel"], tuple(p["levels"] or ()), p["fading"], gate, p["n"], sw["l1_floor"])


def load_arm_map(path) -> dict[str, str]:
    """{"P1": "C", ...} from the sealed file written by scripts/randomise.py."""
    with open(path) as f:
        m = json.load(f)
    assert set(m.values()) <= set(POLICIES), "arm map names an unknown policy"
    return m
