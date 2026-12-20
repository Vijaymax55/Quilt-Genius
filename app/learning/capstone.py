"""Capstone: build and defend. Fully automated, no human in the loop.

Build: the learner writes a small project from their own work, with the assistant available (as in real life).
       Requirements: at least one function and at least two `assert` checks; it must run with every check passing.
Defence (assistance disabled, no coins, no skip):
  1. explain: the system picks one of the learner's functions; the learner explains it; the SOLO judge scores it.
  2. repair:  the system injects a defect into the learner's own code (AST mutation verified to break their checks);
              the learner repairs it until their own checks pass again.
Both parts must pass. Every step is an Attempt (context capstone_build / capstone_explain / capstone_repair) and
the outcome is a GateAttempt for module "CAP".
"""
from __future__ import annotations

import ast
import hashlib
import random

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import llm
from app.core.content import get_content
from app.learning.grading import SOLO_ORDER, grade, solo_at_least
from app.core.models import Attempt, GateAttempt, Learner

RUNS_TEST = [{"name": "runs", "description": "your project runs and every assert passes", "setup": "", "check": "True", "expect": True}]
CAP_RUBRIC = {"id": "solo_explain", "version": "1.0", "judges": "an explanation of what one of the learner's own functions is for and how it works",
              "levels": {"prestructural": "Misses the point or is irrelevant.",
                         "unistructural": "Mentions one aspect of the function without its purpose.",
                         "multistructural": "Describes several steps but not what the function is for as a whole.",
                         "relational": "States what the function is for, what it takes and returns, and how its steps achieve that."},
              "pass_level": "multistructural"}


def _attempts(db: Session, learner_id: int, context: str) -> list[Attempt]:
    return db.scalars(select(Attempt).where(Attempt.learner_id == learner_id, Attempt.context == context).order_by(Attempt.id)).all()


def check_project(code: str) -> list[str]:
    problems = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"Python can't read line {e.lineno}: {e.msg}."]
    funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
    asserts = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    if not funcs:
        problems.append("Define at least one function with def.")
    if len(asserts) < 2:
        problems.append("Add at least two assert lines that check your function gives the right answer.")
    if any(isinstance(n, (ast.Import, ast.ImportFrom)) and any(a.name.split(".")[0] in {"socket", "subprocess", "requests", "urllib", "http"} for a in n.names) for n in ast.walk(tree)):
        problems.append("Keep the project offline: no network or subprocess imports.")
    if len(code) > 20000:
        problems.append("Keep it under 20,000 characters.")
    return problems


def functions(code: str) -> list[tuple[str, str]]:
    tree = ast.parse(code)
    lines = code.splitlines()
    out = []
    for n in tree.body:
        if isinstance(n, ast.FunctionDef):
            out.append((n.name, "\n".join(lines[n.lineno - 1:n.end_lineno])))
    return out


# ------------------------------------------------------------- mutations ---

class _Mutator(ast.NodeTransformer):
    SWAP_CMP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
    SWAP_BIN = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Add, ast.Div: ast.Mult}

    def __init__(self, target: int):
        self.target, self.seen, self.done = target, 0, False

    def _hit(self) -> bool:
        self.seen += 1
        if self.seen - 1 == self.target and not self.done:
            self.done = True
            return True
        return False

    def visit_FunctionDef(self, node):  # only mutate inside the learner's functions, never their asserts
        self.in_func = True
        self.generic_visit(node)
        self.in_func = False
        return node

    def visit_Compare(self, node):
        self.generic_visit(node)
        if getattr(self, "in_func", False) and type(node.ops[0]) in self.SWAP_CMP and self._hit():
            node.ops[0] = self.SWAP_CMP[type(node.ops[0])]()
        return node

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if getattr(self, "in_func", False) and type(node.op) in self.SWAP_BIN and self._hit():
            node.op = self.SWAP_BIN[type(node.op)]()
        return node

    def visit_Constant(self, node):
        if getattr(self, "in_func", False) and isinstance(node.value, int) and not isinstance(node.value, bool) and self._hit():
            return ast.copy_location(ast.Constant(node.value + 1), node)
        return node


def inject_defect(code: str, seed: int) -> str | None:
    """A single-point mutation inside a function that makes the learner's own asserts fail. None if none found."""
    tree = ast.parse(code)
    counter = _Mutator(10 ** 9)
    counter.visit(ast.parse(code))
    n = counter.seen
    order = list(range(n))
    random.Random(seed).shuffle(order)
    for target in order[:25]:
        m = _Mutator(target)
        new = ast.unparse(m.visit(ast.parse(code)))
        if m.done and not grade(new, RUNS_TEST).all_passed:
            return new
    return None


# ----------------------------------------------------------------- state ---

def state(db: Session, learner: Learner) -> dict:
    builds = [a for a in _attempts(db, learner.id, "capstone_build") if a.correct]
    explains = _attempts(db, learner.id, "capstone_explain")
    repairs = _attempts(db, learner.id, "capstone_repair")
    passed = db.scalar(select(GateAttempt.id).where(GateAttempt.learner_id == learner.id, GateAttempt.module == "CAP",
                                                    GateAttempt.passed.is_(True)).limit(1)) is not None
    if passed:
        return {"stage": "done"}
    if not builds:
        return {"stage": "build"}
    code = builds[-1].answer_text
    seed = int(hashlib.sha256(f"{learner.pseudo_id}|{builds[-1].id}".encode()).hexdigest()[:8], 16)
    fns = functions(code)
    fname, fcode = fns[seed % len(fns)]
    after = builds[-1].id
    exp_ok = any(a.correct and a.id > after for a in explains)
    if not exp_ok:
        return {"stage": "explain", "function": fname, "function_code": fcode, "build_id": after,
                "tries": sum(1 for a in explains if a.id > after)}
    mutated = inject_defect(code, seed)
    if mutated is None:
        return {"stage": "rebuild", "reason": "Your checks didn't catch any small change we tried. Add stronger asserts, then resubmit."}
    return {"stage": "repair", "mutated": mutated, "build_id": after, "tries": sum(1 for a in repairs if a.id > after)}


def _attempt(db, learner, context, item_id, correct, score, answer, verdict, content_hash) -> Attempt:
    n = db.query(Attempt).filter(Attempt.learner_id == learner.id, Attempt.item_id == item_id).count() + 1
    a = Attempt(learner_id=learner.id, module="CAP", topic="capstone", item_id=item_id, item_type="capstone",
                context=context, attempt_no=n, tier=None if context != "capstone_build" else 2, correct=correct,
                score=score, answer_text=answer, verdict_json=verdict, content_version=content_hash)
    db.add(a)
    db.flush()
    return a


def submit_build(db: Session, learner: Learner, title: str, code: str) -> dict:
    problems = check_project(code)
    g = None
    if not problems:
        g = grade(code, RUNS_TEST)
        if not g.all_passed:
            err = (g.results[0].get("error") or {})
            problems.append(f"It stopped with {err.get('type', 'an error')}" + (f" on line {err['line']}" if err.get("line") else "")
                            + ": " + (err.get("message") or "") + ". Every assert must pass before you defend it.")
    _attempt(db, learner, "capstone_build", "capstone.build", not problems, float(not problems), code,
             {"title": title[:120], "problems": problems}, get_content().hash)
    return {"ok": not problems, "problems": problems}


def submit_explain(db: Session, learner: Learner, text: str) -> dict:
    st = state(db, learner)
    if st["stage"] != "explain":
        raise PermissionError("not in the explain stage")
    item = {"id": f"capstone.explain.{st['function']}", "prompt": f"Explain your function {st['function']}: what it is for, "
            "what it needs and returns, and how it does it.", "code": st["function_code"], "rubric": "solo_explain",
            # no reference answer exists for the learner's own code; the offline fallback judge uses its identifiers
            "model_answer": " ".join(sorted({n.id for n in ast.walk(ast.parse(st["function_code"])) if isinstance(n, ast.Name)}
                                            | {a.arg for n in ast.walk(ast.parse(st["function_code"])) if isinstance(n, ast.FunctionDef) for a in n.args.args}))
                            + " returns"}
    j = llm.judge(db, learner, item, text, "explanation", CAP_RUBRIC)
    ok = solo_at_least(j["solo_level"], CAP_RUBRIC["pass_level"])
    _attempt(db, learner, "capstone_explain", "capstone.explain", ok, SOLO_ORDER.index(j["solo_level"]) / 3, text,
             {"function": st["function"], "judge": {"solo_level": j["solo_level"]}}, get_content().hash)
    return {"ok": ok, "level": j["solo_level"]}


def submit_repair(db: Session, learner: Learner, code: str) -> dict:
    st = state(db, learner)
    if st["stage"] != "repair":
        raise PermissionError("not in the repair stage")
    g = grade(code, RUNS_TEST)
    ok = g.all_passed and len(check_project(code)) == 0
    a = _attempt(db, learner, "capstone_repair", "capstone.repair", ok, float(ok), code,
                 {"passed": g.passed, "error": (g.results[0].get("error") or {}).get("type")}, get_content().hash)
    if ok:
        db.add(GateAttempt(learner_id=learner.id, module="CAP", gate_kind="module", topic=None, item_id="capstone.defence",
                           attempt_id=a.id, passed=True))
    return {"ok": ok, "error": (g.results[0].get("error") or {}) if not ok else None}


def passed(db: Session, learner_id: int) -> bool:
    return db.scalar(select(GateAttempt.id).where(GateAttempt.learner_id == learner_id, GateAttempt.module == "CAP",
                                                  GateAttempt.passed.is_(True)).limit(1)) is not None
