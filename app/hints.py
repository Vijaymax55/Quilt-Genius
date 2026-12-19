"""The hint ladder, the L3 cache and the guardrail filter.

L1, L2 and L4 are pre-generated, human-reviewed YAML (content/concepts/*.yaml).
Only L3 is generated live, because it must point at the learner's own code.
No level, under any condition, returns the solution to the current problem.
"""
from __future__ import annotations

import ast
import builtins
import copy
import hashlib
import re
import time

from sqlalchemy.orm import Session

from . import llm
from .events import emit
from .models import L3Cache

# What each level gives, and the one-line confirmation shown before it opens.
LEVELS = {
    1: {"icon": "bulb", "name": "The idea", "gives": "What this problem is really asking, in plain words.",
        "confirm": "This restates the idea behind the problem. Open it?"},
    2: {"icon": "steps", "name": "A plan", "gives": "The steps to get there, in words. No code.",
        "confirm": "This breaks the task into steps, in words. Open it?"},
    3: {"icon": "target", "name": "Where to look", "gives": "Which line of your code to look at, and what kind of issue it is.",
        "confirm": "This points to the line that needs another look. Open it?"},
    4: {"icon": "book", "name": "A worked example", "gives": "A full solution to a similar (different) problem.",
        "confirm": "This shows a worked solution to a similar problem. Open it?"},
}


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ---------------------------------------------------------------- guardrail ---

_BUILTINS = set(dir(builtins))
_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_INLINE = re.compile(r"`([^`\n]+)`")


class _Renamer(ast.NodeTransformer):
    """Rename every non-builtin identifier to v0, v1, ... in order of first appearance."""

    def __init__(self):
        self.map: dict[str, str] = {}

    def _n(self, name: str) -> str:
        if name in _BUILTINS:
            return name
        return self.map.setdefault(name, f"v{len(self.map)}")

    def visit_Name(self, node):
        node.id = self._n(node.id)
        return node

    def visit_arg(self, node):
        node.arg = self._n(node.arg)
        node.annotation = None
        return node

    def visit_FunctionDef(self, node):
        node.name = self._n(node.name)
        node.returns = None
        if node.body and isinstance(node.body[0], ast.Expr) and isinstance(getattr(node.body[0], "value", None), ast.Constant) \
                and isinstance(node.body[0].value.value, str) and len(node.body) > 1:
            node.body = node.body[1:]  # drop docstring
        self.generic_visit(node)
        return node


def _norm(node: ast.AST) -> str:
    return ast.dump(_Renamer().visit(copy.deepcopy(node)), annotate_fields=False, include_attributes=False)


def _header(node: ast.stmt) -> ast.stmt:
    """A compound statement with its body replaced by `pass`: the line a learner would type."""
    h = copy.deepcopy(node)
    for attr in ("body", "orelse", "finalbody", "handlers"):
        if hasattr(h, attr):
            setattr(h, attr, [ast.Pass()] if attr == "body" else [])
    return h


def _trivial(st: ast.stmt) -> bool:
    if isinstance(st, (ast.Pass, ast.Break, ast.Continue, ast.Import, ast.ImportFrom)):
        return True
    if isinstance(st, ast.Expr) and isinstance(st.value, (ast.Name, ast.Constant)):
        return True
    if isinstance(st, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and isinstance(st.value, ast.Constant):
        return True
    return False


def _signatures(tree: ast.AST) -> set[str]:
    sigs = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and not _trivial(node):
            sigs.add(_norm(node))
            if hasattr(node, "body"):
                sigs.add(_norm(_header(node)))
    return sigs


def _parse_snippet(s: str) -> ast.AST | None:
    s = s.strip()
    if not s:
        return None
    for candidate in (s, s + "\n    pass" if s.endswith(":") else None):
        if candidate is None:
            continue
        try:
            return ast.parse(candidate)
        except SyntaxError:
            continue
    return None


def _snippets(text: str) -> list[str]:
    out = [m.group(1) for m in _FENCE.finditer(text)]
    out += [m.group(1) for m in _INLINE.finditer(text)]
    out += [ln for ln in _FENCE.sub("", text).splitlines()]
    return out


def leak_reason(text: str, solution: str) -> str | None:
    """Guardrail for generated text. Returns a rejection reason, or None if the text may be served.

    1. A fenced code block of more than one line is rejected outright.
    2. Any Python statement in the text (fenced, inline or a bare line) whose normalised AST
       matches a statement, or a compound-statement header, of the reference solution is rejected.
    """
    for m in _FENCE.finditer(text):
        if sum(1 for ln in m.group(1).splitlines() if ln.strip()) > 1:
            return "multi_line_code_block"
    sol_sigs = _signatures(ast.parse(solution))
    for snip in _snippets(text):
        tree = _parse_snippet(snip)
        if tree is None:
            continue
        for st in tree.body:
            if _trivial(st):
                continue
            if _norm(st) in sol_sigs or (hasattr(st, "body") and _norm(_header(st)) in sol_sigs):
                return "matches_solution_structure"
    return None


def contains_code(text: str) -> bool:
    """For reviewed L1/L2 text: true if it contains any fenced block or a parseable non-trivial statement."""
    if _FENCE.search(text):
        return True
    for ln in text.splitlines():
        tree = _parse_snippet(ln)
        if tree and any(not _trivial(st) for st in tree.body):
            return True
    return False


def l4_leaks(example_solution: str, solution: str) -> str | None:
    """A worked example must be a DIFFERENT problem: not the same program, and no compound
    statement of the current solution may appear in it whole."""
    ex, cur = ast.parse(example_solution), ast.parse(solution)
    if _norm(ex) == _norm(cur):
        return "same_program"
    ex_sigs = {_norm(n) for n in ast.walk(ex) if isinstance(n, ast.stmt)}
    for n in ast.walk(cur):
        if isinstance(n, ast.stmt) and hasattr(n, "body") and _norm(n) in ex_sigs:
            return "shares_compound_statement"
    return None


# ------------------------------------------------------------------ serving ---

def normalise_code(code: str) -> str:
    try:
        return ast.unparse(ast.parse(code))  # strips comments and formatting
    except SyntaxError:
        return "\n".join(ln.rstrip() for ln in code.splitlines() if ln.strip())


def reviewed(problem: dict, level: int):
    h = problem["hints"]
    return {1: h["l1"], 2: h["l2"], 4: h["l4"]}[level]


def serve_l3(db: Session, *, participant, session_id, problem: dict, code: str, failing: dict | None) -> dict:
    """Returns {"text", "source", "filter_triggered", "regenerated", "downgraded_to", "provider_failed"}."""
    res = {"source": "live", "filter_triggered": False, "regenerated": False,
           "downgraded_to": None, "provider_failed": False}
    if failing is None:
        return {**res, "source": "reviewed", "text": "Every check is passing with this code. You can submit it."}
    key = (problem["id"], sha(normalise_code(code)))
    hit = db.get(L3Cache, key)
    if hit:
        return {**res, "source": "cached", "text": hit.body}

    provider = llm.get_provider()
    for attempt in (1, 2):
        t0 = time.perf_counter()
        try:
            text, _tokens = provider.generate(3, problem, code, failing=failing)
            llm.log_call(participant.code, 3, problem["id"], code, text, True, (time.perf_counter() - t0) * 1000)
        except llm.ProviderError as e:
            llm.log_call(participant.code, 3, problem["id"], code, None, False, (time.perf_counter() - t0) * 1000)
            emit(db, participant.id, "provider_failed", {"level": 3, "reason": str(e)[:300]},
                 session_id=session_id, problem_id=problem["id"])
            return {**res, "source": "fallback", "provider_failed": True, "downgraded_to": 2,
                    "text": reviewed(problem, 2)}
        reason = leak_reason(text, problem["solution"])
        if reason is None:
            db.merge(L3Cache(problem_id=key[0], code_hash=key[1], body=text))
            return {**res, "text": text}
        res["filter_triggered"] = True
        emit(db, participant.id, "filter_triggered", {"attempt": attempt, "reason": reason, "rejected_text": text},
             session_id=session_id, problem_id=problem["id"])
        if attempt == 1:
            res["regenerated"] = True
    # Second rejection: downgrade silently to the reviewed L2 text.
    return {**res, "source": "fallback", "downgraded_to": 2, "text": reviewed(problem, 2)}
