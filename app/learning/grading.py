"""Grading for every item type.

Code items run app/static/py/harness.py (the same file the browser runs in Pyodide) in a sandboxed subprocess:
isolated interpreter, empty environment, throwaway directory, wall-clock timeout, resource caps, networking
modules removed. Free-text parts go to the SOLO judge (llm.judge). Exact-match types are deterministic.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import settings

HARNESS = Path(__file__).resolve().parents[1] / "static" / "py" / "harness.py"
SOLO_ORDER = ["prestructural", "unistructural", "multistructural", "relational"]


@dataclass
class Grade:
    passed: int
    total: int
    results: list = field(default_factory=list)
    error_class: str | None = None

    @property
    def all_passed(self) -> bool:
        return self.total > 0 and self.passed == self.total


def grade(code: str, tests: list[dict]) -> Grade:
    per_test = settings.grade_timeout_per_test
    payload = json.dumps({"code": code, "tests": tests, "timeout": per_test})
    wall = per_test * max(1, len(tests)) + 5
    results = None
    with tempfile.TemporaryDirectory(prefix="quilt-grade-") as tmp:
        try:
            proc = subprocess.run([sys.executable, "-I", "-S", str(HARNESS), str(settings.grade_memory_mb)],
                                  input=payload, capture_output=True, text=True, timeout=wall, cwd=tmp,
                                  env={"PYTHONIOENCODING": "utf-8"})
            results = json.loads(proc.stdout) if proc.stdout.strip() else None
        except (subprocess.TimeoutExpired, json.JSONDecodeError):
            results = None
    if results is None:
        results = [{"name": t["name"], "description": t.get("description", ""), "passed": False, "kind": "timeout",
                    "expected": repr(t.get("expect")), "got": None, "stdout": "",
                    "error": {"type": "Timeout", "message": "the code was still running when time ran out",
                              "line": None, "traceback": ""}} for t in tests]
    n_pass = sum(1 for r in results if r["passed"])
    err = next((r["error"]["type"] for r in results if r.get("error")), None)
    return Grade(n_pass, len(results), results, err)


def norm_output(s: str) -> str:
    lines = [ln.rstrip() for ln in str(s).replace("\r\n", "\n").strip().split("\n")]
    return "\n".join(re.sub(r"[ \t]+", " ", ln) for ln in lines)


def norm_cell(s: str) -> str:
    s = str(s).strip().replace('"', "'")
    try:
        f = float(s)
        return repr(f) if "." in s or "e" in s.lower() else str(int(f))
    except ValueError:
        return s


class MarkingUnavailable(RuntimeError):
    """The item cannot be marked right now (no model). It is never recorded as a wrong answer."""


@dataclass
class Result:
    correct: bool
    score: float
    feedback_key: str
    feedback_args: dict = field(default_factory=dict)
    verdict: dict = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    runtime_ms: int = 0
    take_up: str | None = None  # evidence of take-up this result provides, if any


def solo_at_least(level: str, minimum: str) -> bool:
    return SOLO_ORDER.index(level) >= SOLO_ORDER.index(minimum) if level in SOLO_ORDER else False


def grade_item(item: dict, answer: dict, *, judge=None, rubrics: dict | None = None) -> Result:
    """answer: {"text": str} | {"code": str} | {"cells": {var: value}} | {"line": int, "text": str}
    | {"choice": int, "text": str} | {"spec": str}. `judge(item, text, field)` -> dict with solo_level."""
    t0 = time.monotonic()
    typ = item["type"]
    rub = (rubrics or {}).get(item.get("rubric") or "", {})
    pass_level = rub.get("pass_level", "relational" if typ == "explain_plain" else "multistructural")

    def done(r: Result) -> Result:
        r.runtime_ms = int((time.monotonic() - t0) * 1000)
        return r

    if typ == "predict_output":
        ok = norm_output(answer.get("text", "")) == norm_output(item["answer"])
        return done(Result(ok, float(ok), "fb.correct" if ok else "fb.predict.wrong",
                           verdict={"expected": norm_output(item["answer"]) if ok else None}))
    if typ == "trace_state":
        want = item["trace"]["vars"]
        cells = answer.get("cells") or {}
        per = {k: norm_cell(cells.get(k, "")) == norm_cell(v) for k, v in want.items()}
        n_ok = sum(per.values())
        ok = n_ok == len(want)
        return done(Result(ok, n_ok / len(want), "fb.correct" if ok else "fb.trace.wrong",
                           {"n": len(want) - n_ok, "total": len(want)}, verdict={"cells": per}))
    if typ in ("write_code", "fix_defect"):
        g = grade(answer.get("code", ""), item["tests"])
        res = g.results
        stdout = "\n".join(r.get("stdout", "") for r in res if r.get("stdout"))[:4000]
        err = next((r["error"] for r in res if r.get("error")), None)
        stderr = (err or {}).get("traceback") or (f"{err['type']}: {err['message']}" if err else "")
        if g.all_passed:
            key, args = "fb.correct", {}
        elif err and err.get("line"):
            key, args = "fb.code.error", {"etype": err["type"], "line": err["line"]}
        else:
            key, args = "fb.code.wrong", {"passed": g.passed, "total": g.total}
        public = [{k: r.get(k) for k in ("name", "description", "passed", "expected", "got", "kind")} for r in res]
        return done(Result(g.all_passed, g.passed / max(1, g.total), key, args, {"tests": public},
                           stdout, stderr[:4000]))
    if typ == "explain_plain":
        j = judge(item, answer.get("text", ""), "explanation")
        ok = solo_at_least(j["solo_level"], pass_level)
        return done(Result(ok, SOLO_ORDER.index(j["solo_level"]) / 3, "fb.correct" if ok else "fb.explain.wrong",
                           verdict={"judge": j}, take_up="passing_explanation" if ok else None))
    if typ == "find_defect":
        line_ok = int(answer.get("line") or 0) == int(item["defect_line"])
        if not line_ok:
            return done(Result(False, 0.0, "fb.defect.line", verdict={"line_ok": False}))
        j = judge(item, answer.get("text", ""), "reason")
        ok = solo_at_least(j["solo_level"], pass_level)
        return done(Result(ok, 0.5 + 0.5 * ok, "fb.correct" if ok else "fb.defect.reason",
                           verdict={"line_ok": True, "judge": j}))
    if typ == "choose_shape":
        choice_ok = int(answer.get("choice", -1)) == int(item["answer"])
        if not choice_ok:
            return done(Result(False, 0.0, "fb.choose.wrong", verdict={"choice_ok": False}))
        j = judge(item, answer.get("text", ""), "justification")
        ok = solo_at_least(j["solo_level"], pass_level)
        return done(Result(ok, 0.5 + 0.5 * ok, "fb.correct" if ok else "fb.choose.reason",
                           verdict={"choice_ok": True, "judge": j}))
    if typ == "review_generated":
        pick_ok = int(answer.get("choice", -1)) == int(item["defective"])
        if not pick_ok:
            return done(Result(False, 0.0, "fb.review.wrong", verdict={"pick_ok": False}))
        j = judge(item, answer.get("text", ""), "explanation")
        ok = solo_at_least(j["solo_level"], pass_level)
        return done(Result(ok, 0.5 + 0.5 * ok, "fb.correct" if ok else "fb.explain.wrong",
                           verdict={"pick_ok": True, "judge": j}))
    if typ == "write_spec":
        from app.ai import llm
        code = llm.code_from_spec(answer.get("spec", ""), answer.get("learner_pseudo", ""))
        if code is None:
            raise MarkingUnavailable("write_spec needs a live model")
        g = grade(code, item["tests"])
        return done(Result(g.all_passed, g.passed / max(1, g.total), "fb.correct" if g.all_passed else "fb.spec.wrong",
                           {"failed": g.total - g.passed}, {"generated_code": code}))
    raise ValueError(f"unknown item type {typ}")
