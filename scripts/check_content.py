"""Phase 0 acceptance check for content.

  * every concept has at least `problems_per_concept` problems (default 8)
  * every problem's reference solution passes its own tests (through the real server grader)
  * reviewed L1 and L2 text contains no code; L4 is a different problem, not the current solution
  * every assessment item's reference solution passes its own tests

Human review is still required: two reviewers must agree the L1-L4 text leaks no solution.
This script is the mechanical half of that check.

Usage:  python scripts/check_content.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.content import Content  # noqa: E402
from app.config import settings  # noqa: E402
from app.grading import grade  # noqa: E402
from app.hints import contains_code, l4_leaks  # noqa: E402
from app.policy import SWITCHES  # noqa: E402


def check(content: Content) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    lessons = content.lessons
    for c in content.concepts:
        if c["trial"] and len(c["problems"]) < SWITCHES["problems_per_concept"]:
            problems.append(f"{c['slug']}: {len(c['problems'])} problems, need >= {SWITCHES['problems_per_concept']}")
        if not c["trial"]:
            if len(c["problems"]) < 6:
                problems.append(f"{c['slug']}: tutor topic has {len(c['problems'])} problems, need >= 6")
            if len({p["difficulty"] for p in c["problems"]}) < 2:
                problems.append(f"{c['slug']}: needs at least two difficulty tiers")
        lesson = lessons.get(c["slug"])
        if not lesson or not all(lesson.get(k) for k in ("intro", "points", "example", "mistakes")):
            problems.append(f"{c['slug']}: missing or incomplete lesson")
        else:
            for p in c["problems"]:
                reason = l4_leaks(lesson["example"], p["solution"])
                if reason:
                    problems.append(f"{c['slug']}: lesson example {reason} with {p['id']}")
        for p in c["problems"]:
            pid = p["id"]
            if pid in seen:
                problems.append(f"{pid}: duplicate id")
            seen.add(pid)
            g = grade(p["solution"], p["tests"])
            if not g.all_passed:
                bad = next(r for r in g.results if not r["passed"])
                problems.append(f"{pid}: reference solution passes {g.passed}/{g.total} "
                                f"(first open: {bad['name']} expected {bad['expected']} got {bad['got']} {bad.get('error')})")
            if len(p["tests"]) < 3:
                problems.append(f"{pid}: fewer than 3 tests")
            h = p.get("hints", {})
            for lv in ("l1", "l2"):
                if not h.get(lv):
                    problems.append(f"{pid}: missing {lv}")
                elif contains_code(h[lv]):
                    problems.append(f"{pid}: {lv} contains code")
            l4 = h.get("l4") or {}
            if not all(l4.get(k) for k in ("problem", "solution", "explanation")):
                problems.append(f"{pid}: incomplete l4")
            else:
                reason = l4_leaks(l4["solution"], p["solution"])
                if reason:
                    problems.append(f"{pid}: l4 {reason}")
    for fid, form in content.forms.items():
        if len(form["items"]) < 10:
            problems.append(f"form {fid}: {len(form['items'])} items, need 10")
        for it in form["items"]:
            g = grade(it["solution"], it["tests"])
            if not g.all_passed:
                bad = next(r for r in g.results if not r["passed"])
                problems.append(f"{it['id']}: reference solution passes {g.passed}/{g.total} "
                                f"(first open: {bad['name']} expected {bad['expected']} got {bad['got']} {bad.get('error')})")
    return problems


if __name__ == "__main__":
    content = Content(settings.content_dir)
    found = check(content)
    n = len(content.problems)
    print(f"{len(content.concepts)} concepts, {n} problems, {sum(len(f['items']) for f in content.forms.values())} assessment items")
    for line in found:
        print("  -", line)
    print("OK" if not found else f"{len(found)} issue(s)")
    sys.exit(1 if found else 0)
