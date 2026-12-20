"""What the assistance panel shows at each tier, built from authored item content only (no model).

Tier 1 worked example (all steps), tier 2 faded steps (last step blanked first, up to 3),
tier 3 hint ladder conceptual -> locational -> specific, tier 4 diagnostic question only, tier 5 nothing.
Output is identical across pet species apart from the pet's name.

Never the answer: every piece passes `leaks()` before it is shown. A worked example always leaves at least its
final step for the learner, and any step or hint that would spell out the exact output, the final variable
values or a line of the solution is withheld (blanked, or replaced by a nudge toward it).
"""
from __future__ import annotations

import re

from app.core.strings import t

HINT_ORDER = ["conceptual", "locational", "specific"]
BLANK = "____"


def _norm(x: str) -> str:
    return " ".join(str(x).lower().replace("'", "").replace('"', "").split())


def _has(text: str, piece: str) -> bool:
    piece = _norm(piece)
    if not piece:
        return False
    if len(piece) <= 4:
        return re.search(rf"(?<![\w.]){re.escape(piece)}(?![\w])", text) is not None
    return piece in text


def leaks(item: dict, text: str) -> bool:
    """True when `text` would give away the exact answer to `item`."""
    if not text:
        return False
    t_ = _norm(text)
    typ = item.get("type")
    if typ == "predict_output" and item.get("answer") is not None:
        lines = [ln for ln in str(item["answer"]).splitlines() if ln.strip()] or [str(item["answer"])]
        hits = sum(1 for ln in lines if _has(t_, ln))
        return hits >= max(1, round(0.6 * len(lines)))
    if typ == "trace_state" and item.get("trace"):
        vals = [str(v) for v in item["trace"]["vars"].values()]
        return bool(vals) and all(_has(t_, v) for v in vals)
    if typ in ("write_code", "fix_defect") and item.get("solution"):
        starter = {_norm(x) for x in str(item.get("starter", "")).splitlines()}
        key = [_norm(x) for x in str(item["solution"]).splitlines() if len(x.strip()) >= 6 and _norm(x) not in starter]
        return bool(key) and all(k in t_ for k in key)  # some lines may be shown; the whole solution never is
    return False


def _steps_text(steps: list, blanked: set) -> str:
    out = []
    for i, s in enumerate(steps):
        code = BLANK if i in blanked else s["code"]
        out.append(f"Step {i + 1}: {s['explain'] if i not in blanked else 'Your turn: what goes here?'}\n    {code}")
    return "\n".join(out)


def _safe_steps(item: dict, n_blank: int) -> str:
    """Blank from the last step backwards: at least `n_blank`, and more until nothing gives the answer away."""
    steps = item["worked_example"]["steps"]
    n = max(1, min(n_blank, len(steps)))
    while True:
        text = _steps_text(steps, set(range(len(steps) - n, len(steps))))
        if n >= len(steps) or not leaks(item, text):
            return text
        n += 1


def worked_example(item: dict) -> str:
    return _safe_steps(item, 1) + "\n\nThe last step is yours: type it in the editor yourself."


def faded_steps(item: dict, n_blank: int) -> str:
    return _safe_steps(item, max(2, min(3, n_blank + 1)))


def nudge(item: dict, text: str, pet: str = "") -> str:
    """A hint that would give the answer away becomes a nudge toward it."""
    if not leaks(item, text):
        return text
    loc = (item.get("hints") or {}).get("locational", "")
    return (loc + " " if loc and not leaks(item, loc) else "") + "You're close: work it through line by line and the answer is yours."


def build(item: dict, tier: int, *, pet: str, served: list[str]) -> dict | None:
    """Next piece of authored assistance. `served` = assistance kinds already shown on this item.
    Returns {kind, text, question} or None when there is nothing more at this tier."""
    q = _question(item, served)
    if tier == 1:
        return {"kind": "worked_example", "text": worked_example(item), "question": q}
    if tier == 2:
        n = 1 + sum(1 for k in served if k == "faded_steps")
        return {"kind": "faded_steps", "text": faded_steps(item, n), "question": q}
    if tier == 3:
        for i, level in enumerate(HINT_ORDER):
            kind = f"hint_{level}"
            if kind not in served:
                return {"kind": kind, "text": nudge(item, item["hints"][level], pet), "question": q}
        return {"kind": "question", "text": t("panel.no_more_hints", pet), "question": q} if q else None
    if tier == 4:
        return {"kind": "question", "text": "", "question": q} if q else None
    return None


def _question(item: dict, served: list[str]) -> dict | None:
    qs = item.get("questions") or []
    if not qs:
        return None
    i = sum(1 for k in served if k == "question") % len(qs)
    return {"index": i, "ask": qs[i]["ask"]}


def check_answer(item: dict, index: int, answer: str) -> bool:
    qs = item.get("questions") or []
    if not (0 <= index < len(qs)):
        return False
    import re
    a = " ".join(answer.lower().split())

    def hit(acc: str) -> bool:
        acc = acc.lower()
        if len(acc) <= 3:  # short answers ("no", "7", "int") must be whole words
            return re.search(rf"(?<![\w.]){re.escape(acc)}(?![\w])", a) is not None
        return acc in a
    return bool(a) and any(hit(acc) for acc in qs[index]["accept"])
