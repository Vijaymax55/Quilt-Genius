"""The companion's help, built from authored item content only (no model). Always three steps, on every question:

1. nudge            one small hint
2. direction        what the question is asking and how to go about it
3. answer_in_words  the answer itself in plain English. For coding questions, numbered steps; never code to copy.

Steps 1 and 2 pass `leaks()` before they are shown: anything that would spell out the answer is withheld.
Asking again after step 3 repeats step 3. Output is identical across species apart from the companion's name.
"""
from __future__ import annotations

import re

from app.learning import words

STEPS = ["nudge", "direction", "answer_in_words"]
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


CLOSER = "You're close: work it through line by line and the answer is yours."
ASKS = {"predict_output": "You are asked for exactly what Python shows on screen, line by line.",
        "trace_state": "You are asked what each name holds once the code has run.",
        "find_defect": "You are asked for the one line that causes the problem, and the reason.",
        "fix_defect": "The code is nearly right. You are asked to change what is wrong and keep the rest.",
        "write_code": "You are asked to write a few lines that do what the task says.",
        "choose_shape": "You are asked to pick the best fit and say why.",
        "review_generated": "You are asked which version goes wrong, and on what kind of data.",
        "explain_plain": "You are asked what the code is for as a whole, in your own words.",
        "write_spec": "You are asked to describe the job so clearly that nothing is left to guess."}


def nudge(item: dict, text: str, pet: str = "") -> str:
    """A hint that would give the answer away becomes a nudge toward it."""
    if not leaks(item, text):
        return text
    loc = (item.get("hints") or {}).get("locational", "")
    return (loc + " " if loc and not leaks(item, loc) else "") + CLOSER


def _sentence(x: str) -> str:
    x = str(x).strip()
    return x if x[-1:] in ".?!:" else x + "."


def direction(item: dict) -> str:
    hints = item.get("hints") or {}
    parts = [str(hints[k]) for k in ("locational", "specific") if hints.get(k) and not leaks(item, str(hints[k]))]
    parts = parts or [str(hints.get("conceptual") or CLOSER)]
    text = ASKS.get(item["type"], "") + "\n" + "\n".join(_sentence(p) for p in parts)
    return text if not leaks(item, text) else ASKS.get(item["type"], "") + "\n" + CLOSER


def answer_in_words(item: dict) -> str:
    typ, why = item["type"], str((item.get("hints") or {}).get("specific") or "")
    if typ == "predict_output":
        lines = str(item["answer"]).splitlines() or [""]
        shown = f"It prints: {lines[0]}" if len(lines) == 1 else "It prints, one per line:\n" + "\n".join(f"Line {i}: {x}" for i, x in enumerate(lines, 1))
        return shown + (f"\nWhy: {why}" if why else "")
    if typ == "trace_state":
        return "At the end:\n" + "\n".join(f"{k} is {v}" for k, v in item["trace"]["vars"].items()) + (f"\nWhy: {why}" if why else "")
    if typ == "find_defect":
        return f"It is line {item['defect_line']}.\n{item['model_answer']}"
    if typ == "choose_shape":
        return f"The best fit is: {item['choices'][item['answer']]}\n{item['model_answer']}"
    if typ == "review_generated":
        return f"It is version {item['defective'] + 1}.\n{item['model_answer']}"
    if typ == "explain_plain":
        return f"One good way to say it: {item['model_answer']}"
    if typ == "write_spec":
        return "Your description should cover all of this:\n" + "\n".join(f"{i}. {_sentence(x['description'])}" for i, x in enumerate(item["tests"], 1))
    return "Here is what to write, step by step:\n" + "\n".join(words.steps(item["solution"], item.get("starter") or ""))


def step_for(shown: int) -> int:
    """Which step comes next, given how much help this question has already had."""
    return min(shown, len(STEPS) - 1) + 1


def build(item: dict, step: int, *, pet: str = "") -> dict:
    """The help for step 1, 2 or 3: {kind, text, question}. Only step 2 comes with a question to think about."""
    if step <= 1:
        text, q = nudge(item, _sentence((item.get("hints") or {}).get("conceptual") or CLOSER), pet), None
    elif step == 2:
        text, q = direction(item), _question(item)
    else:
        text, q = answer_in_words(item), None
    return {"kind": STEPS[max(1, min(3, step)) - 1], "text": text, "question": q}


def _question(item: dict) -> dict | None:
    qs = item.get("questions") or []
    return {"index": 0, "ask": qs[0]["ask"]} if qs else None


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
