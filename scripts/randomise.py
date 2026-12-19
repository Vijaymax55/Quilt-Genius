"""EXTERNAL randomisation. Run by someone not involved in delivery; Quilt never runs this.

Input : a CSV with columns `code,pre_pct` (from scripts/pre_scores.py).
Output: a sealed allocation CSV (code, arm_code, block_id, stratum, allocated_at) for
        scripts/import_assignments.py, and, the first time only, the arm map
        {"P1": "C", ...} that must be kept OUTSIDE the application and away from analysts.

Design: screen out anyone above the pre-test cut (default 40%), stratify by pre-test score,
permuted blocks within strata, neutral arm codes P1-P4.

Usage:
  python scripts/randomise.py --input pre_scores.csv --out allocation.csv \
      --arm-map /secure/arm_map.json --seed 20261201 [--block-size 4] [--screen-cut 40]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import secrets
from datetime import UTC, datetime
from pathlib import Path

ARMS = ["P1", "P2", "P3", "P4"]
POLICY_LETTERS = ["A", "B", "C", "D"]


def stratum_of(pre_pct: float) -> str:
    return "low" if pre_pct < 20 else "mid"


def allocate(rows: list[dict], seed: int, block_size: int, cut: float):
    if block_size % len(ARMS):
        raise SystemExit("block size must be a multiple of 4")
    rng = random.Random(seed)
    eligible = [r for r in rows if float(r["pre_pct"]) <= cut]
    screened = [r for r in rows if float(r["pre_pct"]) > cut]
    out = []
    by_stratum: dict[str, list[dict]] = {}
    for r in sorted(eligible, key=lambda r: r["code"]):
        by_stratum.setdefault(stratum_of(float(r["pre_pct"])), []).append(r)
    now = datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
    for stratum, members in sorted(by_stratum.items()):
        rng.shuffle(members)  # order of arrival must not predict arm
        for b in range(0, len(members), block_size):
            block = ARMS * (block_size // len(ARMS))
            rng.shuffle(block)
            block_id = f"{stratum}-{b // block_size + 1:03d}"
            for r, arm in zip(members[b:b + block_size], block):
                out.append({"code": r["code"], "arm_code": arm, "block_id": block_id,
                            "stratum": stratum, "allocated_at": now})
    return out, screened


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--arm-map", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--block-size", type=int, default=4)
    ap.add_argument("--screen-cut", type=float, default=40.0)
    a = ap.parse_args()

    with open(a.input) as f:
        rows = list(csv.DictReader(f))
    alloc, screened = allocate(rows, a.seed, a.block_size, a.screen_cut)

    with open(a.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["code", "arm_code", "block_id", "stratum", "allocated_at"])
        w.writeheader()
        w.writerows(alloc)

    map_path = Path(a.arm_map)
    if not map_path.exists():
        letters = POLICY_LETTERS[:]
        random.Random(secrets.randbits(64)).shuffle(letters)  # independent of the allocation seed
        map_path.parent.mkdir(parents=True, exist_ok=True)
        map_path.write_text(json.dumps(dict(zip(ARMS, letters)), indent=2))
        map_path.chmod(0o600)
        print(f"wrote NEW arm map to {map_path} (keep it away from analysts)")
    print(f"allocated {len(alloc)}; screened out {len(screened)} above {a.screen_cut}%")
    for r in screened:
        print("  screened:", r["code"])


if __name__ == "__main__":
    main()
