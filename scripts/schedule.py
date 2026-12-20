"""Periodic job (cron, e.g. hourly): re-engagement and delayed-test emails, then the arm-integrity check.
Exit status 2 and a loud message if any integrity invariant is violated."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.research import scheduling  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402


def main() -> int:
    with SessionLocal() as db:
        print("emails:", scheduling.run(db))
        v = scheduling.integrity_violations(db)
    if v:
        print("!!! ARM INTEGRITY VIOLATION !!!", file=sys.stderr)
        for x in v:
            print("  ", x, file=sys.stderr)
        return 2
    print("arm integrity: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
