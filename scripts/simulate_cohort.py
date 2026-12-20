"""End-to-end simulated cohort against a RUNNING server, over real HTTP.

  python scripts/simulate_cohort.py [base_url=http://127.0.0.1:8765] [learners=4]

Every simulated learner: signs up (name, email, password) -> picks and names a companion -> joins the optional study ->
every module with practice (some wrong answers, help requests, diagnostic answers, a skip) -> every module gate ->
capstone build + automated defence -> both post-tests -> closing questionnaire -> delayed test (due date moved
forward in the DB) -> RGI. Then: arm-integrity check, export, replay. Exits non-zero on the first failure.
"""
from __future__ import annotations

import random
import re
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.content import get_content  # noqa: E402
from app.core.db import SessionLocal, now  # noqa: E402
from app.core.models import Enrolment, Learner, RetentionGap  # noqa: E402

H = {"x-quilt": "1"}
C = get_content()


def right(it: dict) -> dict:
    t = it["type"]
    if t == "predict_output":
        return {"text": it["answer"]}
    if t == "trace_state":
        return {"cells": dict(it["trace"]["vars"])}
    if t in ("write_code", "fix_defect"):
        return {"code": it["solution"]}
    if t == "write_spec":
        return {"spec": it.get("model_answer") or it["prompt"]}
    if t == "explain_plain":
        return {"text": it["model_answer"]}
    if t == "find_defect":
        return {"line": it["defect_line"], "text": it["model_answer"]}
    if t == "choose_shape":
        return {"choice": it["answer"], "text": it["model_answer"]}
    if t == "review_generated":
        return {"choice": it["defective"], "text": it["model_answer"]}
    raise ValueError(t)


def wrong(it: dict) -> dict:
    t = it["type"]
    if t in ("trace_state",):
        return {"cells": {k: "?" for k in it["trace"]["vars"]}}
    if t in ("write_code", "fix_defect"):
        return {"code": "pass\n"}
    if t in ("find_defect",):
        return {"line": 999, "text": "?"}
    if t in ("choose_shape", "review_generated"):
        return {"choice": 99, "text": "?"}
    if t == "write_spec":
        return {"spec": "?"}
    return {"text": "?"}


class Fail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise Fail(msg)


def item_id_from(html: str) -> str:
    m = re.search(r'<script id="page-data" type="application/json">(.*?)</script>', html, re.S)
    check(m, "page-data missing")
    import json
    return json.loads(m.group(1))["item"]["id"]


def run_learner(base: str, n: int, rng: random.Random) -> dict:
    c = httpx.Client(base_url=base, follow_redirects=True, timeout=60)
    email = f"sim-{uuid.uuid4().hex[:8]}@sim.quilt"
    r = c.post("/signup", data={"first_name": "Sim", "last_name": f"Learner{n}", "email": email, "password": "simulated learner pass"})
    check("Pick your learning buddy" in r.text, "signup did not reach the companion step")
    sp = rng.choice(C.pets)["id"]
    r = c.post("/welcome", data={"species": sp, "name": f"Sim{n}"})
    check(f"Meet Sim{n}" in r.text, "meet screen missing")
    check('id="study-invite"' in c.get("/map").text, "research invitation missing")
    r = c.post("/study/join", data={"agree": "yes"})  # simulated learners take part, so the check-ins are exercised
    check("Thank you for taking part" in r.text, "joining the study failed")
    stats = {"items": 0, "wrong": 0, "help": 0, "skips": 0, "gates": 0}
    # learning loop until the programme ends
    for step in range(3000):
        r = c.get("/learn")
        if "/capstone" in str(r.url) or "/assess/home" in str(r.url):
            break
        check(r.status_code == 200 and "page-data" in r.text, f"learn page broken at step {step}: {r.status_code} {r.url}")
        iid = item_id_from(r.text)
        it = C.items[iid]
        ctx_gate = "checkpoint" in r.text and "Submit" in r.text and 'id="panel"' not in r.text
        if 'id="panel"' in r.text and rng.random() < 0.3:
            h = c.post("/api/assist", headers=H, json={"item_id": iid}).json()
            stats["help"] += 1
            if h.get("question") and rng.random() < 0.7:
                q = it["questions"][h["question"]["index"]]
                c.post("/api/question", headers=H, json={"item_id": iid, "index": h["question"]["index"], "answer": q["accept"][0]})
        if 'id="skip"' in r.text and stats["skips"] == 0 and step > 25:
            s = c.post("/api/skip", headers=H, json={"item_id": iid, "seconds": 9})
            if s.status_code == 200:
                stats["skips"] += 1
                continue
        ok = ctx_gate or rng.random() > 0.2
        res = c.post("/api/submit", headers=H, json={"item_id": iid, "answer": right(it) if ok else wrong(it),
                                                     "telemetry": {"first_keystroke_ms": rng.randint(500, 9000), "edit_count": rng.randint(1, 40),
                                                                   "runs": rng.randint(0, 3), "active_ms": rng.randint(5000, 90000),
                                                                   "idle_ms": rng.randint(0, 20000), "paste_count": 0}})
        check(res.status_code == 200, f"submit {res.status_code} {res.text[:200]}")
        out = res.json()
        stats["items"] += 1
        stats["gates"] += 1 if out.get("module_complete") else 0
        if not out["correct"]:
            stats["wrong"] += 1
            if out.get("next") == "retry":
                if rng.random() < 0.5:
                    c.post("/api/move-on", headers=H, json={"item_id": iid})
                else:
                    c.post("/api/submit", headers=H, json={"item_id": iid, "answer": right(it), "telemetry": {}})
    else:
        raise Fail("programme never ended")
    with SessionLocal() as db:
        entry = db.scalar(select(Learner).where(Learner.email == email)).entry_module
    stats["entry"] = entry
    expected = len([m for m in C.module_order[C.module_order.index(entry):] if C.has_content(m)])
    check(stats["gates"] == expected, f"gates passed {stats['gates']} expected {expected}")
    # capstone
    r = c.get("/capstone")
    check("Build something small" in r.text, "capstone build missing")
    project = ("def tidy(names):\n    out = []\n    for n in names:\n        if len(n.strip()) > 0:\n            out.append(n.strip().title())\n"
               "    return out\n\nassert tidy([' asha ', '', 'LEE']) == ['Asha', 'Lee']\nassert tidy([]) == []\n")
    check(c.post("/api/capstone/build", headers=H, json={"title": "Tidy names", "code": project}).json()["ok"], "capstone build rejected")
    r = c.post("/api/capstone/explain", headers=H, json={"text": "tidy returns a clean list of names: it loops over names n, so each "
                                                                 "non empty n is stripped, title cased and appended to out, then returns out"}).json()
    check(r["ok"], f"capstone explain {r}")
    check(c.post("/api/capstone/repair", headers=H, json={"code": project}).json()["ok"], "capstone repair failed")
    # post-tests, closing survey
    for _ in range(2):
        r = c.get("/assess/home")
        kind = re.search(r'href="/assess/(post_\w+)"', r.text)
        check(kind, "post-test not offered")
        kind = kind.group(1)
        for it in __import__("app.research.instruments", fromlist=["x"]).items_for(kind, form_for(email, kind)):
            ans = right(it) if rng.random() < 0.75 else wrong(it)
            if kind == "post_assisted" and rng.random() < 0.3:
                c.post("/api/assess/chat", headers=H, json={"item_id": it["id"], "message": "what should I look at?"})
            rr = c.post("/api/assess/answer", headers=H, json={"kind": kind, "item_id": it["id"], "answer": ans, "telemetry": {}})
            check(rr.status_code == 200, f"{kind} {rr.status_code}")
    r = c.get("/assess/home")
    check("/survey/end" in r.text, "closing survey not offered")
    form = {f"{k}.{it['key']}": str(ins["scale"]["max"]) for k, ins in C.instruments.items() if "end" in ins["waves"] for it in ins["items"]}
    c.post("/survey/end", data=form)
    # delayed test: move the due date into the past (simulating three weeks)
    with SessionLocal() as db:
        l = db.scalar(select(Learner).where(Learner.email == email))
        e = db.scalar(select(Enrolment).where(Enrolment.learner_id == l.id))
        check(e is not None and e.programme_ended_at is not None and e.delayed_due_at is not None,
              "post-tests did not schedule the delayed test")
        check(19 <= (e.delayed_due_at - e.programme_ended_at).days <= 21, "delayed test not three weeks out")
        e.delayed_due_at = now() - timedelta(minutes=1)
        db.commit()
        lid = l.id
    r = c.get("/assess/home")
    check("/assess/delayed" in r.text, "delayed test not offered")
    c.get("/assess/delayed")
    for it in C.assessments["delayed"]["forms"]["D"]:
        rr = c.post("/api/assess/answer", headers=H, json={"kind": "delayed", "item_id": it["id"],
                                                         "answer": right(it) if rng.random() < 0.6 else wrong(it), "telemetry": {}})
        check(rr.status_code == 200, f"delayed {rr.status_code}")
    with SessionLocal() as db:
        rgi = db.scalar(select(RetentionGap).where(RetentionGap.learner_id == lid))
        check(rgi is not None, "RGI not computed")
    for p in ("/me", "/map", "/pet", "/settings", "/settings/export"):
        check(c.get(p).status_code == 200, f"{p} failed")
    stats["rgi"] = round(rgi.rgi, 3)
    return stats


def form_for(email: str, kind: str) -> str:
    from app.research.instruments import form_for as f
    with SessionLocal() as db:
        return f(db.scalar(select(Learner).where(Learner.email == email)), kind)


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    rng = random.Random(int(time.time()))
    for path in ("/", "/about", "/journey", "/curriculum", "/privacy", "/terms", "/login", "/signup", "/forgot"):
        r = httpx.get(base + path, timeout=30)
        check(r.status_code == 200, f"{path} {r.status_code}")
    t0 = time.time()
    for i in range(n):
        s = run_learner(base, i, rng)
        print(f"learner {i + 1}/{n}: {s}")
    from app.research.scheduling import integrity_violations
    with SessionLocal() as db:
        v = integrity_violations(db)
    check(not v, f"integrity violations: {v[:5]}")
    import tempfile
    from scripts.export import export
    counts = export(Path(tempfile.mkdtemp(prefix="quilt-sim-export-")))
    check(counts["attempt"] > 0 and counts["assistance_event"] > 0, f"export empty {counts}")
    from app.core.models import LearnSession
    from scripts.replay import reconstruct
    with SessionLocal() as db:
        sid = db.scalars(select(LearnSession).order_by(LearnSession.id.desc())).first().id
        check(any(r["kind"] == "attempt" for r in reconstruct(db, sid)), "replay empty")
    print(f"ALL OK: {n} learners end to end in {time.time() - t0:.0f}s; integrity OK; export {counts['attempt']} attempts; replay OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Fail as e:
        print("FAIL:", e)
        sys.exit(1)
