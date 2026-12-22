"""Validate the content tree: schema for every item, every reference solution passes its tests,
no authored hint leaks the solution, and every module with content has at least the item floor.
Shortfalls against the manifest's per-topic item_target and per-module gate_variants are WARNINGS (printed as a
table), never failures, so content can grow towards the targets without blocking a release.

Exit status 1 on any failure (CI gate).  Usage: python scripts/check_content.py [content_dir]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.content import CODE_TYPES, Content  # noqa: E402
from app.learning.grading import grade  # noqa: E402


def check(root: Path) -> list[str]:
    try:
        c = Content(root)
    except Exception as e:  # noqa: BLE001
        return [f"content failed to load: {e}"]
    errs = list(c.errors)
    for it in c.items.values():
        if it["type"] in CODE_TYPES and it.get("tests") and it.get("solution"):
            g = grade(it["solution"], it["tests"])
            if not g.all_passed:
                errs.append(f"{it['id']}: reference solution fails {g.total - g.passed}/{g.total} tests")
        sol = (it.get("solution") or "").strip()
        for k, h in (it.get("hints") or {}).items():
            if sol and len(sol) > 12 and sol in str(h):
                errs.append(f"{it['id']}: hint {k} contains the full solution")
    for m in c.modules:
        if c.has_content(m["id"]):
            n = sum(len(c.practice_items(t)) for t in m["topic_ids"])
            if n < c.item_floor:
                errs.append(f"{m['id']}: {n} practice items, below the floor of {c.item_floor}")
            if not c.gates.get(m["id"]):
                errs.append(f"{m['id']}: has practice content but no gate item")
            for t in m["topic_ids"]:
                if not c.practice_items(t):
                    errs.append(f"{m['id']}/{t}: no practice items")
                if not c.comprehension_item(t):
                    errs.append(f"{m['id']}/{t}: no explain_plain comprehension gate")
    return errs


def shortfall(c: Content) -> tuple[list[tuple], list[str]]:
    """Rows (module, topic, have, target, short) plus warning lines, for item_target and gate_variants."""
    rows, warns = [], []
    for m in c.modules:
        for t in m["topics"]:
            target = int(t.get("item_target") or 0)
            have = len(c.practice_items(t["id"]))
            rows.append((m["id"], t["id"], have, target, max(0, target - have)))
            if have < target:
                warns.append(f"{m['id']}/{t['id']}: {have} of {target} practice items")
        want, got = int(m.get("gate_variants") or 0), len(c.gates.get(m["id"], []))
        rows.append((m["id"], "(gate variants)", got, want, max(0, want - got)))
        if got < want:
            warns.append(f"{m['id']}: {got} of {want} gate variants")
    return rows, warns


def print_shortfall(rows: list[tuple]) -> None:
    print(f"{'module':<7}{'topic':<22}{'have':>5}{'target':>7}{'short':>6}")
    for r in rows:
        print(f"{r[0]:<7}{r[1]:<22}{r[2]:>5}{r[3]:>7}{r[4]:>6}")
    tot = [sum(r[i] for r in rows if r[1] != "(gate variants)") for i in (2, 3, 4)]
    print(f"{'total':<29}{tot[0]:>5}{tot[1]:>7}{tot[2]:>6}  (practice items)")


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "content"
    errs = check(root)
    c = Content(root) if not errs else None
    for e in errs:
        print("FAIL", e)
    if errs:
        print(f"{len(errs)} problem(s)")
        return 1
    rows, warns = shortfall(c)
    if warns:
        for w in warns:
            print("WARN", w)
        print_shortfall([r for r in rows if r[4]] or rows)
    print(f"content OK  version {c.hash[:12]}  {c.summary()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
