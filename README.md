# Quilt

A browser-based Python practice environment that **withdraws AI help as a learner proves they no longer need it**.
Quilt is the measuring instrument for a pre-registered randomised controlled trial: four assistance policies over
identical content, with every byte of the manipulation reconstructible from an append-only event log.

> Build brief: [`Quilt — Build Specification for Claude Code.md`](./Quilt%20—%20Build%20Specification%20for%20Claude%20Code.md).
> Where the spec and product instinct disagree, the spec wins. Everything below follows it; the deliberate
> interpretations are listed in [Decisions and deviations](#decisions-and-deviations).

---

## Contents

1. [Quick start](#quick-start)
2. [Local URLs, ports and credentials](#local-urls-ports-and-credentials)
3. [Blueprint](#blueprint): architecture, the four arms, the fading engine
4. [Technology](#technology)
5. [Project structure](#project-structure)
6. [Running the study: step by step](#running-the-study-step-by-step)
7. [Testing and acceptance status](#testing-and-acceptance-status)
8. [Configuration reference](#configuration-reference)
9. [Deploying for the trial](#deploying-for-the-trial)
10. [Decisions and deviations](#decisions-and-deviations)
11. [Before the pilot: open items](#before-the-pilot-open-items)

---

## Quick start

Requirements: macOS or Linux, [uv](https://docs.astral.sh/uv/), and Python 3.12 (uv installs it if missing).
Node is **not** needed to run Quilt (the editor bundle is pre-built and committed).

```bash
make setup        # .venv with Python 3.12, dependencies, a .env with a fresh secret key
make migrate      # create the SQLite database (var/quilt.db) via Alembic
make dev-data     # DEV ONLY: demo participants, one per arm (see Credentials)
make test         # 43 tests: fading, replay, guardrail, no-help mode, arm diff, export, content
make run          # http://127.0.0.1:8765
```

Open <http://127.0.0.1:8765> and sign in with a demo code such as `QDEMO-0003`.

---

## Local URLs, ports and credentials

### Ports scanned on this machine (30 Nov 2026)

| Port | State | Held by |
| --- | --- | --- |
| 5000, 7000 | in use | macOS Control Center (AirPlay receiver) |
| 5432 | in use | PostgreSQL 16 (Homebrew) |
| 8080, 8081 | in use | ssh tunnels |
| 11434 | in use | Ollama |
| 17500, 17600, 17603 | in use | Dropbox |
| 3000, 8000, 8001, 8010, 8100, **8765**, 8800, 9000 | free | none |

Quilt uses **8765** (`QUILT_PORT` in `.env`), avoiding the commonly contended 8000/8080. `make ports` re-checks it
before `make run` starts the server.

### URLs

| URL | What |
| --- | --- |
| <http://127.0.0.1:8765/> | Participant sign-in (code only) |
| <http://127.0.0.1:8765/journey> | Concept journey (10 topics, independence rungs) |
| <http://127.0.0.1:8765/practice> | Practice: problem, editor, help panel |
| <http://127.0.0.1:8765/assess/pre> (`/immediate`, `/delayed`) | Tests: separate routes and templates, no help |
| <http://127.0.0.1:8765/rate/login> | Blinded rater view |
| <http://127.0.0.1:8765/healthz> | Health check |

### Credentials used in development

| What | Where / value | Notes |
| --- | --- | --- |
| Demo participants | `QDEMO-0001` … `QDEMO-0004` | One per arm. `make dev-data` prints which code got which policy (dev only, never in a trial). |
| Fresh demo participant | `QDEMO-NEW1` | Walks consent → pre-test → calibration → survey → "waiting for allocation". |
| Session secret | `QUILT_SECRET_KEY` in `.env` | Generated randomly by `make setup`. |
| Rater token | `QUILT_RATER_TOKEN` in `.env` | Random `dev-rater-…` value; enter it with any handle at `/rate/login`. |
| Arm map | `secrets/arm_map.json` | Sealed P1–P4 → policy map. Outside `app/`, git-ignored. |
| Identity store | `secrets/identities.db` | Names/emails, a separate database (`scripts/identities.py`). |
| LLM | `QUILT_LLM_PROVIDER=stub` | Offline stub by default. For live L3 hints and Arm A chat, set `anthropic` plus `ANTHROPIC_API_KEY` (or `ant auth login`). |
| Local Postgres | `postgresql+psycopg://<you>@localhost:5432/<db>` | Optional locally; the migration was verified on PostgreSQL 16. |

`.env`, `var/`, `secrets/` and `exports/` are git-ignored. Never commit them.

---

## Blueprint

### Architecture: the browser asks, the server decides, the log remembers

```mermaid
flowchart LR
  subgraph Browser["Browser (thin client)"]
    ED["CodeMirror 6<br/>(no autocomplete, no lint)"]
    PW["Pyodide in a Web Worker<br/>fast, NON-authoritative runs"]
    HP["Help panel<br/>(opened only by choice)"]
  end
  subgraph Server["FastAPI server"]
    POL["policy.py<br/>4-arm config"]
    FAD["fading.py<br/>pure (state, event) → state"]
    GR["grading.py<br/>sandboxed subprocess<br/>AUTHORITATIVE"]
    HN["hints.py<br/>ladder · L3 cache · guardrail"]
    LLM["llm.py<br/>one generate() method"]
  end
  DB[("events (append-only)<br/>+ materialised concept_state")]
  ED -- run --> PW
  ED -- submit / autosave --> GR
  HP -- hint / chat --> HN --> LLM
  GR --> FAD
  HN --> FAD
  POL --> FAD
  FAD --> DB
  DB -- scripts/replay.py --> FAD
```

* The **same harness file** (`app/static/harness.py`) runs in Pyodide and on the server. Only the server result moves
  `u` and `s`; the client never computes, caches or sends fading state.
* Every state change goes through `practice.record()`: **store the event, then apply the pure fading function**.
  `scripts/replay.py` walks the stored log through the same function and must match `concept_state` row for row.
* `events` is append-only in the ORM **and** in the database (triggers on SQLite and Postgres).

### The four arms: one code path, one config

`app/policy.py` is the manipulation's ground truth:

```python
POLICIES = {
    "A": {"channel": "chat",   "levels": None,         "fading": False, "gate": "any_correct", "n": 3},
    "B": {"channel": "ladder", "levels": [1, 2, 3, 4], "fading": False, "gate": "GATE_RULE",   "n": 3},
    "C": {"channel": "ladder", "levels": [1, 2, 3, 4], "fading": True,  "gate": "GATE_RULE",   "n": 3},
    "D": {"channel": "docs",   "levels": None,         "fading": False, "gate": "any_correct", "n": 3},
}
```

Participants carry only a neutral code (P1–P4). The P → A–D map is a sealed file written by the external randomiser
and kept outside the app. One template (`practice.html`) serves every arm; everything arm-specific is inside
`<aside id="help-panel">`, and a test asserts the rendered pages of all four arms are identical outside it.

### The hint ladder

| Level | Gives | Source |
| --- | --- | --- |
| L1 The idea | the concept, in plain words | reviewed YAML |
| L2 A plan | sub-steps in prose, no code | reviewed YAML |
| L3 Where to look | the line/region and the category of issue | **live LLM**, cached on `(problem, sha256(normalised code))`, guardrail-filtered |
| L4 A worked example | full solution to a *different* problem | reviewed YAML, opens only after a typed self-explanation |

Every level sits behind a one-line confirmation (shown, decision and dwell time are logged). **No path, at any `u`,
after any number of failures, reveals the current problem's solution.**

**Guardrail on L3** (`hints.leak_reason`): reject any fenced block over one line; reject any statement (fenced,
inline or bare) whose name-normalised AST matches a statement or compound-statement header of the reference
solution; regenerate once; on a second rejection **silently serve the reviewed L2**. Provider failure → reviewed L2
plus a `provider_failed` event. The learner never sees an error screen.

### The fading engine (`app/fading.py`, 123 lines)

| `u` (unassisted solves) | Levels that exist (Arm C) |
| --- | --- |
| 0 | L1 L2 L3 L4 |
| 1 | L1 L2 L3 |
| 2 | L1 L2 |
| ≥ 3 | L1 (the L1 floor) |

* **Availability keys on `u`, the gate on `s`** (current unassisted streak). Narrowing is monotone.
* **Assisted** = any help taken between first open and the passing submit (sticky, survives reopening; a hint dismissed
  unread still counts; in Arm A a chat prompt counts; doc links do not).
* **Mercy rule**: 3 consecutive failing submissions on one problem while nothing deeper than L2 exists → one level
  deeper for that problem only; logged `mercy_fired`; the solve counts as assisted.
* **Pool exhaustion**: 8 problems per concept; exhausting the pool without the gate → advance with
  `gate_forced = true` (not mastered). Never loops back.
* **Gate** (`QUILT_GATE_RULE`): `yoked` (default; B and C both need `s ≥ 3`, so *only availability differs*) or
  `as_protocol` (B: 3 correct; C: 3 unassisted).

### What the learner sees: engaging, within the trial's rules

Engagement comes from **named levels and visible progression** (the only gamification spec §10 allows, and the
only kind the evidence supports), rendered with care. There are no points, XP, streaks, badges, leaderboards or
avatars. Everything below is identical in all four arms, and a test enforces that.

* **Skill path** (`/journey`): a winding path of the 10 topics grouped into four named levels (Foundations →
  Working with data → Real-world files → Analyst). Each node has its own icon and a four-segment progress ring
  (the independence rungs). Complete topics turn green with a check, the current topic says "YOU ARE HERE", and
  upcoming ones are muted with no padlock.
* **Progress infographic**: a donut of topics complete, plus tiles for problems solved and solved on your own, and a
  "Continue" hero card for the current topic.
* **Celebrations**: a solve shows a check that pops in and a short confetti burst. Opening a topic's gate shows a
  "Topic complete" moment with the filled ring and what's next. All motion is one-shot and skipped under
  `prefers-reduced-motion`. Rungs animate only when they fill, never when emptying.
* **Icons** throughout from one cached SVG sprite (`app/static/icons.svg`, about 4 KB, no icon font): concepts,
  hint levels, actions and results.
* **Light, professional palette**: white surfaces, a calm indigo accent, green reserved for "complete" (always with
  a check icon and a label), plus a selected dark theme.
* **Pre-test in the ARENA style**: a friendly framing ("Let's see where you're starting"), step dots per task, and an
  **"I don't know"** button on every task (logged as `item_skip`). It changes nobody's starting point. A task left
  untouched, or skipped, scores 0, even if a stub like `pass` happens to satisfy a check.

* **Independence meter**: four rungs that fill as `u` rises ("Working with support" → "You can do this one unaided."),
  identical in every arm. No padlocks, no "help reduced", no absent level ever mentioned.
* **Failure framing**: "Not yet — 2 of 4 checks passing", a segmented bar (shape *and* label), "This check expects X;
  it got Y", raw traceback behind "Show details". Focus returns to the line the check points to.
* **Salience cue** after 20 s with no edit/run/keystroke: the Help button gains weight and border. No text, no popup,
  no motion loop (weight only under `prefers-reduced-motion`).
* **Session arc** (never a countdown); at 50 minutes a soft stopping point: "You solved 4 problems, 2 of them unaided."

---

## Technology

| Layer | Choice | Why |
| --- | --- | --- |
| Backend | **FastAPI**, **SQLAlchemy 2**, **Alembic** | Spec §5; migrations from the first commit |
| Database | **SQLite** (local, WAL) / **PostgreSQL 16** (trial) | Identical schema; verified on both |
| Templates | **Jinja2**, server-rendered | No front-end framework (performance budget §11) |
| Editor | **CodeMirror 6**, vendored single bundle (126 KB gzip) | Syntax highlighting only; built from `frontend/editor-entry.js` |
| Client Python | **Pyodide 0.27** in a terminable Web Worker | Instant feedback; infinite loops kill the worker, not the page |
| Server grading | `python -I -S` subprocess with rlimits, wall-clock timeout, networking modules removed | Authoritative; verified in the Linux container (no sockets, no fork, 256 MB cap) |
| LLM | **Anthropic Claude** (`claude-opus-5-5`, effort `low`, server-side refusal fallback) behind `llm.generate()`; offline stub | One method, injectable for tests; no participant identifier sent |
| Export | **PyArrow** → CSV + Parquet + generated codebook | One command for the OSF dataset |
| Tooling | **uv**, pytest, Makefile, Docker | Reproducible from a cold clone |

Page weight: practice HTML ≈ 7 KB, CSS 3 KB, app JS 7 KB (gzip). Measured locally: DOMContentLoaded 44 ms, editor
84 ms, Python runner ready 0.9 s (lazy, after first paint; the page is readable and typable before it).

---

## Project structure

```
Quilt/
├── app/
│   ├── main.py              # FastAPI app: routes only
│   ├── policy.py            # THE MANIPULATION: 4-arm config + §14 switches (54 lines)
│   ├── fading.py            # pure fading function, no I/O (123 lines)
│   ├── practice.py          # orchestration: sessions, record(), submit, hints, chat
│   ├── grading.py           # authoritative sandboxed grader
│   ├── hints.py             # ladder, L3 cache, guardrail filter
│   ├── llm.py               # provider wrapper (Anthropic + stub)
│   ├── events.py            # append-only emitter; client/server event whitelists
│   ├── models.py            # SQLAlchemy models (each column's comment = codebook definition)
│   ├── taxonomy.py          # error-pattern taxonomy, one file
│   ├── content.py           # YAML loader + DB sync
│   ├── config.py / db.py / markup.py
│   ├── assess/              # SEPARATE assessment routes + templates, blinded rater view
│   ├── templates/           # practice, journey, login, consent, survey
│   └── static/
│       ├── harness.py       # the test harness: runs in Pyodide AND on the server
│       ├── js/              # practice.js, assess.js, common.js, pyworker.js
│       ├── css/quilt.css    # light + dark themes, 320 px up
│       └── vendor/codemirror.js
├── content/
│   ├── concepts/            # 10 concepts × 8 problems: prompt, tests, solution, reviewed L1/L2/L4
│   ├── assessment/forms.yaml# 3 parallel forms × 10 transfer items + rubric
│   └── surveys.yaml         # self-report instrument (placeholder wording)
├── scripts/
│   ├── randomise.py         # EXTERNAL: stratified permuted blocks → sealed allocation + arm map
│   ├── import_assignments.py# loads the sealed table, records its sha256, refuses changes
│   ├── replay.py            # rebuild concept_state + attempts from events and diff
│   ├── export.py            # CSV + Parquet + codebook (+ derived measures)
│   ├── check_content.py     # Phase 0 checks
│   ├── enrol.py / identities.py / pre_scores.py
│   ├── dev_setup.py         # DEV ONLY demo participants
│   └── build_editor.sh      # rebuild the CodeMirror bundle (Node)
├── tests/                   # 43 tests (see below)
├── migrations/              # Alembic (incl. append-only triggers)
├── deploy/                  # docker-compose (app + Postgres), nightly encrypted backup
├── frontend/editor-entry.js # CodeMirror bundle source
├── Dockerfile · Makefile · pyproject.toml · uv.lock · .env.example
```

Content: 10 concepts in prerequisite order: Variables, Conditionals, Loops, Lists, Dictionaries, Functions, Reading
files, Handling errors, Cleaning text, Summarising data. All 80 problems are framed in work contexts (survey
responses, budgets, monthly reports, district indicators).

---

## Running the study: step by step

```bash
# 1. Enrol: codes only; names go to the separate identity store
.venv/bin/python scripts/enrol.py --count 40 --out codes.csv
.venv/bin/python scripts/identities.py add QABC-1234 --name "…" --email "…"

# 2. Participants sign in → consent → pre-test (8 items, tool-free, calibration before/after) → survey

# 3. Hand pre-test scores to the independent randomiser (operational file, contains codes)
.venv/bin/python scripts/pre_scores.py --out pre_scores.csv

# 4. The RANDOMISER (not the delivery team) runs, on their own machine:
python scripts/randomise.py --input pre_scores.csv --out allocation.csv \
       --arm-map /secure/arm_map.json --seed <secret> --block-size 4 --screen-cut 40
#    screens out > 40%, stratifies, permuted blocks; writes the arm map ONCE

# 5. Delivery imports the sealed table (sha256 recorded; existing arms can never change)
.venv/bin/python scripts/import_assignments.py allocation.csv

# 6. Six 50-minute self-scheduled sessions; then the immediate post-test opens automatically,
#    and the delayed post-test (10 items, 0–30, primary outcome) 14 days after session 6.

# 7. Every week:
make replay       # must print "replay: identical"
make export       # exports/<date>/: one CSV + Parquet per table, derived_* measures, codebook.md

# 8. Blinded scoring at /rate/login: random order, no code/arm/test kind; 20% double-scored
```

---

## Testing and acceptance status

`make test` runs 43 tests (about 7 s). `make check-content` and `make replay` are the operational checks.

| Phase | Acceptance test (spec §12) | Status |
| --- | --- | --- |
| 0 Content | every reference solution passes its own tests; hint text leaks no solution | ✅ mechanical check passes for 80 problems + 30 items (`check_content.py`). ⚠️ The **two-reviewer human sign-off is still required.** |
| 1 Core loop | a concept completed end to end; the log reconstructs every attempt | ✅ `test_replay.py` |
| 2 Ladder | filter rejects a planted leak and downgrades to L2; no level returns the solution | ✅ `test_guardrail.py` |
| 3 Fading | §4 unit suite; replay matches row for row | ✅ `test_fading.py` (13 sequences) + `test_replay.py` (incl. mercy, pool exhaustion, tamper detection) |
| 4 Chat | B and C rendered pages differ only inside the help panel | ✅ `test_arms.py` (all four arms compared) |
| 5 Assessment | help unreachable by URL, keyboard, console or API | ✅ `test_no_help_mode.py`, `test_assessment.py` |
| 6 Export | runs from a cold clone; no column undefined | ✅ `test_export.py`, `make export` |
| 7 Pilot | 12 participants end to end | ⏳ human study step: instrumentation is ready (mercy / filter rates, pause distribution, form equivalence, session length all fall out of the export) |

Also verified by hand in a headless browser: editor and runner load, local runs, infinite-loop kill and restart,
help panel and Escape, salience cue at 20 s, chat and docs arms, 320 px layout, dark theme, and the full fresh-participant
onboarding through pre-test and survey. No console errors. Postgres 16: migration applies and the triggers block
UPDATE and DELETE on `events`.

---

## Configuration reference

All settings live in `.env` (see `.env.example`).

| Variable | Default | Meaning |
| --- | --- | --- |
| `QUILT_ENV` | `dev` | `dev` allows `dev_setup.py` and non-HTTPS cookies |
| `QUILT_DATABASE_URL` | `sqlite:///var/quilt.db` | Study DB (Postgres for the trial) |
| `QUILT_IDENTITY_DATABASE_URL` | `sqlite:///secrets/identities.db` | Separate identity store |
| `QUILT_ARM_MAP` | `secrets/arm_map.json` | Sealed P-code → policy map |
| `QUILT_LLM_PROVIDER` | `stub` | `stub` or `anthropic` |
| `QUILT_L3_MODEL` / `QUILT_CHAT_MODEL` | `claude-opus-5-5` | Models for L3 and Arm A |
| `QUILT_LLM_TIMEOUT` | `12` | Hard timeout (s); on expiry the reviewed L2 is served |
| `QUILT_GATE_RULE` | `yoked` | §14 switch: `yoked` / `as_protocol` |
| `QUILT_PROBLEMS_PER_CONCEPT` | `8` | §14 switch: pool size |
| `QUILT_L1_FLOOR` | `true` | §14 switch: L1 at every `u` |
| `QUILT_IDLE_SALIENCE_SECONDS` | `20` | §14 switch: salience cue delay |
| `QUILT_SESSION_MINUTES` / `_GAP_MINUTES` | `50` / `30` | Soft session end; idle gap that starts a new session |
| `QUILT_PRACTICE_SESSIONS` / `QUILT_DELAY_DAYS` | `6` / `14` | When the post-tests open |
| `QUILT_GRADE_TIMEOUT_PER_TEST` / `_MEMORY_MB` | `2` / `256` | Server sandbox limits |
| `QUILT_PYODIDE_URL` | jsDelivr v0.27.7 | Pyodide location (self-host if the CDN is blocked) |
| `QUILT_RATER_TOKEN` | *(empty = off)* | Rater sign-in token |
| `QUILT_BLUR_FLAG_SECONDS` | `60` | Proctoring flag threshold (flag, never exclude) |
| `QUILT_HOST` / `QUILT_PORT` | `127.0.0.1` / `8765` | Local server |

The §14 switches in force are logged on every `session_start` and `concept_start`, and replay uses the logged values.

---

## Deploying for the trial

1. On the VPS: copy the repo and create `.env` with `QUILT_ENV=trial`, a fresh `QUILT_SECRET_KEY`,
   `QUILT_DATABASE_URL=postgresql+psycopg://quilt:…@db:5432/quilt`, and the LLM settings.
2. Put `deploy/secrets/pg_password` and `deploy/secrets/arm_map.json` (from the randomiser) in place, readable only by
   the deploy user. The **identity store stays off this host**.
3. `docker compose -f deploy/docker-compose.yml up -d --build`. The container runs migrations, as a non-root user
   with a read-only filesystem, all capabilities dropped and a pids limit; the app listens on 127.0.0.1:8765.
4. Put a TLS reverse proxy in front (for example Caddy: `quilt.example.org { reverse_proxy 127.0.0.1:8765 }`).
5. Cron `deploy/backup.sh` nightly: `pg_dump | gzip | age` to the custodian's public key, shipped off-box with rclone.

---

## Decisions and deviations

Places where the spec left room, and what was chosen:

* **Schema additions.** These were needed to make the pure function and the replay complete:
  * `concept_state.solved`, `current_problem_id`, `assisted_json`
  * `attempts.concept_id`, `draft_code` (autosave, kept apart from the submitted `code_text`), `submit_count`, `error_class`
  * `events.session_id`, `problem_id`
  * `assessments.deadline_at`, `postdicted_score`, `blur_seconds`, `paste_count`, `flagged`
  * new tables `ratings` (double scoring) and `l3_cache`
* **Identities** live in a separate database managed by `scripts/identities.py`, never in the app DB.
* **What counts as help:** ladder hints and Arm A chat prompts count as assisted. Arm D documentation clicks are logged
  (`docs_open`) but do not count, since docs are the comparison condition's baseline resource.
* **L4 flow:** confirm, then the example's *problem statement* plus the self-explanation box. Submitting the sentence is
  the `hint_request` and opens the worked solution.
* **Calibration** asks "out of N", where N is the test's actual maximum (24 for the 8-item tests, 30 for the delayed
  test), rather than always 30.
* **Tests are timed** (30/45 min, enforced server-side) and show "About N min left". The no-countdown rule applies to
  practice, which has none.
* **Locked browser:** Quilt does not claim one. It requests fullscreen and logs blur, focus, visibility, pastes and
  per-item time, and flags (never excludes) heavy blur. Either adopt Safe Exam Browser for the delayed test or soften
  the paper's wording (§9).
* **Arm-diff test** normalises per-participant session timestamps. Everything else outside the help panel is
  byte-identical across all four arms.
* **Practice closes** once the immediate post-test starts, so the delayed test is not contaminated by extra practice.
* **External tool use:** at the 50-minute soft end, one neutral question (No / A little / A lot) fills `external_use`,
  alongside the count of large pastes.
* **LLM:** `claude-opus-5-5` at `effort: low` with server-side refusal fallback. L3 is cached, so identical code
  never costs a second call. Every request and response is logged to `var/llm.jsonl` against the participant code
  only, never a name.
* `post_study_unlocked` is stored but has no behaviour yet: what "unlocked" grants after the study is a protocol decision.

---

## Before the pilot: open items

1. **Human review of all hint text** (two reviewers, spec Phase 0). The mechanical leak check is necessary, not sufficient.
2. **Self-report instrument:** replace the placeholder wording in `content/surveys.yaml` with the validated
   instrument named in the pre-registration.
3. **Live LLM:** set `QUILT_LLM_PROVIDER=anthropic` and calibrate the L3 filter trigger rate in the pilot.
4. **Locked-browser claim:** decide between Safe Exam Browser and softer wording.
5. **Settle outside the build** (spec §14): power (≈ 69 per arm at d = 0.40 with ANCOVA, r = 0.55), and dose: watch the
   pilot solve rate against the 70% target.
6. **Pyodide hosting:** if participants' networks block jsDelivr, self-host Pyodide and point `QUILT_PYODIDE_URL` at it.
