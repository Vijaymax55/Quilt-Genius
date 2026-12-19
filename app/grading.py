"""Server-side, authoritative grading.

Runs app/static/harness.py (the same file the browser runs in Pyodide) in a
subprocess: isolated interpreter, empty environment, throwaway working
directory, wall-clock timeout, resource caps, networking modules removed.
For the trial VPS, also run the app under a container with no outbound network
(see deploy/) so the sandbox does not rely on Python-level blocking alone.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .config import settings
from .taxonomy import classify_submission

HARNESS = Path(__file__).parent / "static" / "harness.py"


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
    with tempfile.TemporaryDirectory(prefix="quilt-grade-") as tmp:
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-S", str(HARNESS), str(settings.grade_memory_mb)],
                input=payload, capture_output=True, text=True, timeout=wall,
                cwd=tmp, env={"PYTHONIOENCODING": "utf-8"},
            )
            results = json.loads(proc.stdout) if proc.stdout.strip() else None
        except subprocess.TimeoutExpired:
            results = None
        except json.JSONDecodeError:
            results = None
    if results is None:  # the whole run died or hung: treat every check as still running
        results = [{"name": t["name"], "description": t.get("description", ""), "passed": False,
                    "kind": "timeout", "expected": repr(t.get("expect")), "got": None,
                    "expected_json": t.get("expect"), "got_json": None,
                    "error": {"type": "Timeout", "message": "the code was still running when time ran out",
                              "line": None, "traceback": ""}} for t in tests]
    n_pass = sum(1 for r in results if r["passed"])
    return Grade(n_pass, len(results), results, classify_submission(results))


def counts_only(g: Grade) -> dict:
    """Assessment mode: a plain pass/fail count and nothing else."""
    return {"passed": g.passed, "total": g.total}
