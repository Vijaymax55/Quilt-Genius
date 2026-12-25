# Quilt: tech stack & project structure

## 1. Tech stack

| Layer | Technology | Why |
|---|---|---|
| Language | **Python 3.12** | Same minor version as Pyodide, so code runs identically in the browser and on the server |
| Web framework | **FastAPI** + Uvicorn | Async, typed request models (Pydantic), simple routing |
| Pages | **Jinja2** server-rendered HTML | Fast first paint, no frontend build step, works without a JS framework |
| Frontend | **Plain HTML, CSS, JavaScript (ES modules)** | No React/Next.js; small scripts per page in `app/static/js/` |
| Design system | Hand-written CSS with custom properties (`app.css` foundations + components, `pages.css` layouts) | Indigo / teal / amber from the logo, neutral greys, WCAG AA contrast, light + dark, 8px spacing, one shadow level, 120–300 ms ease-out motion, `prefers-reduced-motion` respected |
| Typography | **Inter** (UI) + **JetBrains Mono** (code), self-hosted variable WOFF2 (latin subset) | Fast, no third-party font requests |
| Code editor | **CodeMirror 6** (bundled into one file) | Python highlighting only: no autocomplete, no AI suggestions |
| Python in the browser | **Pyodide** in a Web Worker | "Run" executes the learner's code locally and safely |
| Server marking | Sandboxed Python subprocess running the same `harness.py` | One source of truth for checks |
| Database | **SQLite** (local) / **PostgreSQL 16** (production) via **SQLAlchemy 2** | Same models everywhere |
| Migrations | **Alembic** (`migrations/versions/0001…0005`) | Versioned schema changes |
| Auth | Email + password (**Argon2** hashes), signed session cookie, 6-digit email code for password reset | No third-party auth |
| AI | **OpenAI** (GPT-5.5) for marking free-text explanations and the companion chat | Optional: falls back to an offline marker and authored hints |
| Companion | **3D study pets** in **Three.js** (`app/static/pet3d/`), run in a same-origin frame and driven by `companion.js` over `postMessage` | 5 species × 12 expressions tied to the learner's performance; draggable; a full study room on the pet page; rendered WebP stills for small places and as a no-WebGL fallback |
| Visual effects | Liquid-glass surfaces (`glass.css`: backdrop blur + saturation, bright edges, pointer-following light), per-page ambient light, a **lunar-eclipse theme switch** with a circular View Transition | All off under `prefers-reduced-motion`; glass falls back to solid surfaces where unsupported |
| Packaging | **uv** (`pyproject.toml`, `uv.lock`) | Reproducible installs |
| Deploy | **Docker** + docker-compose (app + Postgres) behind a TLS proxy | One small server is enough |
| Tests | **pytest** (+ FastAPI TestClient); a simulated-cohort script; browser checks with Playwright during development | |

## 2. Project structure

```
Quilt-Genius/
├── README.md                     Overview and quick start
├── Makefile                      setup · migrate · run · test · check-content · export · pets · editor
├── pyproject.toml, uv.lock       Python dependencies
├── alembic.ini                   Migration config
├── .env.example                  Every setting, documented (copy to .env; .env is never committed)
│
├── app/                          The web application (Python package)
│   ├── main.py                   FastAPI app: every route (pages + JSON API), template helpers
│   ├── core/                     Foundations used by everything
│   │   ├── config.py             Settings from .env
│   │   ├── db.py                 SQLAlchemy engine/session
│   │   ├── models.py             All tables (learners, attempts, assistance events, telemetry, …)
│   │   ├── events.py             Append-only event writers (help shown, pet moods, clickstream)
│   │   ├── content.py            Loads and validates everything in content/
│   │   ├── strings.py            All user-facing copy (companion lines, feedback)
│   │   └── markup.py             Small, safe Markdown renderer
│   ├── accounts/auth.py          Sign-up, sign-in, reset codes, joining/leaving the study
│   ├── accounts/dashboard.py     Progress dashboard reads: today's goal, reviews due, activity calendar, milestones
│   ├── learning/                 The learning engine
│   │   ├── learn.py              What's on screen next, submit, help, skip, progress bar data
│   │   ├── adaptive.py           Mastery, topic advancement, item selection, module routing
│   │   ├── policy.py             Help level per topic (how much help is available)
│   │   ├── fading.py             Builds each piece of help; guarantees it never gives the exact answer
│   │   ├── grading.py            Marks every question type (runs code checks in a sandbox)
│   │   ├── spacing.py            Warm-up reviews of earlier topics
│   │   ├── economy.py            Coins and skips
│   │   └── capstone.py           Final project: build, explain, repair
│   ├── companion/pets.py         Pet species and mood reactions
│   ├── companion/vitals.py       The pet's memory / energy / appetite from real progress
│   ├── ai/llm.py                 OpenAI calls (marking + chat) with offline fallbacks and leak filters
│   ├── research/                 Optional study only
│   │   ├── instruments.py        Questionnaires and check-in tests
│   │   └── scheduling.py         Scheduled jobs, integrity checks, email codes
│   ├── data/                     Common-password list
│   ├── templates/
│   │   ├── layout.html           Shared shell: nav (active page marked), search, eclipse theme switch, profile menu, mobile tab bar, command palette, footer
│   │   ├── public/               landing, about, journey (“How it works”), curriculum, privacy, terms
│   │   ├── account/              signup, login, forgot, settings, me (profile & progress)
│   │   ├── companion/            welcome (pick & name), meet, pet (room + all expressions)
│   │   ├── learn/                learn (question screen), map, capstone, no_content
│   │   ├── research/             study (consent), assess, assess_home, survey
│   │   └── partials/             logo, icons, eclipse switch, palette + shortcuts, item, hero preview, brain growth, auth side, study invite
│   └── static/
│       ├── css/                  app.css (tokens, base, components), pages.css (page layouts), glass.css (glass, eclipse, palette)
│       ├── js/                   companion.js (the pet), ui.js (theme, palette, shortcuts), learn.js, item.js, landing.js, reveal.js, track.js, pyworker.js
│       ├── pet3d/                The 3D pet engine (engine.js) and the page it runs in (pet.html)
│       ├── py/harness.py         The check runner (browser via Pyodide and server)
│       ├── pets/<id>/<expr>.webp Stills of the 3D pets, 5 × 12 (rendered by `make pets`)
│       ├── avatars/default.png   The default profile picture
│       ├── fonts/                Inter, JetBrains Mono (+ licence)
│       ├── img/brand/            Favicons and logo icon
│       └── vendor/               codemirror.js, three.bundle.js (Three.js, MIT)
│
├── content/                      All learning material, as YAML/Markdown (no code changes needed to edit)
│   ├── manifest.yaml             Chapters, modules (M0–M10), topics, item targets, capstone
│   ├── items/M0…M10/<topic>/     560 practice questions + 50 comprehension checks
│   ├── gates/                    Three checkpoint variants per module (rotated on retry)
│   ├── concepts/M0…M10/          Short concept notes per topic
│   ├── assessments/              Study check-in tests (pre, post, delayed)
│   ├── rubrics/                  Marking rubrics for free-text answers
│   ├── instruments.yaml          Study questionnaires
│   ├── pets.yaml                 Companion species and the twelve expressions
│   └── archive/v1/               Old v1 lessons (not loaded; source for future modules)
│
├── migrations/                   Alembic environment + versions 0001–0005
├── scripts/                      Command-line tools
│   ├── dev_setup.py              Demo learners
│   ├── check_content.py          Content validator
│   ├── simulate_cohort.py        End-to-end simulated learners over HTTP
│   ├── export.py                 Research export (everyone except closed and test accounts; contacts in one separate file)
│   ├── export_judge_sample.py    Sample of AI-marked answers for human checking
│   ├── replay.py                 Reconstructs a learning session from the logs
│   └── schedule.py               Cron entry point (reminders, integrity check)
├── tests/                        pytest suite (flow, research rules, v2 features)
├── deploy/                       Dockerfile, docker-compose.yml (app + Postgres), backup.sh
├── tools/editor/                 Source + build script for the bundled CodeMirror editor
├── tools/pets/                   render_stills.mjs (renders the 3D pets) + prepare_pets.py (crops them) for make pets
├── assets/brand/                 Master logo files (SVG/PNG) and the default avatar
├── assets/pets/README.md         How the companions are built and when each expression appears
└── docs/                         This document
```

Local-only folders (never committed): `.venv/`, `.env`, `var/` (database, uploads, logs), `secrets/`, `exports/`.

## 3. How a question flows

```
Browser (learn.html + learn.js)                 Server (FastAPI)
────────────────────────────────                ─────────────────────────────────────────────
GET /learn  ─────────────────────────────────▶  learning.learn.screen(): warm-up → checkpoint → practice
                                                adaptive picks the item; progress_view() builds the bar
◀──────────── page with item + progress ──────
"Run"  → Pyodide worker runs harness.py locally (nothing sent)
"Check" → POST /api/submit  ─────────────────▶  grading marks it (code: sandboxed subprocess;
                                                explanations: OpenAI or offline marker)
                                                adaptive updates mastery; policy adjusts help level;
                                                economy awards coins; pets.react() picks a mood
◀──────── result, coins, pet mood, nudge ─────
a green check and the coins earned; the pet changes expression and offers a hint in its lane (never the answer)
"Ask for help" → POST /api/assist  ──────────▶  fading.build() at the learner's help level → leak check
                                                → logged (events.log_assistance) before it's shown
every click / page view → POST /api/track  ──▶  telemetry (research use only if the learner joined the study)
```

## 4. Key rules built into the code

- **Never the answer.** `learning/fading.py: leaks()` checks every hint, worked example and AI reply; worked examples always leave the last step to the learner.
- **Passing a concept.** 3 questions in a row solved alone at the learner's level, or 6 solved in all. Question difficulty is learned from answers (Elo); see `app/learning/adaptive.py`. Learners are never shown the rule.
- **Help has three steps.** A small hint, then the direction, then the answer in plain words, never code. See `app/learning/fading.py`. The first two steps are worded by the local model while the learner reads, held in memory only and removed once used (`app/ai/ready.py`); so run one server process.
- **Checkpoints are solo.** No hints, no skipping, no coins at module checkpoints.
- **Everyone's learning data is captured** and described on the privacy page. `scripts/export.py` keeps names and emails in `learner_contact.csv` only; closed and test accounts are left out.
- **The assistant can't type for you.** No script writes into the editor.
- **Progress dashboard.** `accounts/dashboard.py` only reads existing records (attempts, spacing reviews, checkpoints):
  today's goal, reviews due, a 26-week activity calendar (13 weeks on narrow screens) and eight milestones. It awards
  nothing and never changes coins or learning.
- **Focus mode and preferences.** Focus mode (`ui.js`, <kbd>Ctrl</kbd>+<kbd>.</kbd>) hides the companion, goal, coins and tab bar on
  Learn. Settings > Preferences stores theme, companion visibility and "start in focus mode" in `localStorage`.
- **No research wording in the product.** Click and page tracking continues for every signed-in learner; nothing in the
  interface invites learners to, or mentions, a study.
- **One companion, everywhere.** `companion.js` is loaded once by the layout. Learn uses a lane, My Pet a room, and any
  other page can host the same pet with `partials/perch.html` (Map, Progress); it loads only when scrolled into view,
  respects the learner's "hide" choice and reduced motion, and is absent from assessments.
- **The quilt.** Map and Progress show each module (Map) and topic (Progress) as a patch that fills from real answers
  only (`main.py: _module_views`, read-only); untried topics are empty patches.
- **Design tokens in one place.** Colours, spacing (`--sp-*`), radii, shadows, easing and reading width live in
  `app.css :root`; every text colour is checked for WCAG AA. Glass is used only on the header and tab bars.
- **The companion never covers content.** It lives in an opaque lane the page reserves space for (learning screen) or in
  a stage (landing, pet page). It can be dragged within that space, hidden, and is still and silent at checkpoints.
- **Professional, calm UI.** One primary action per screen, status shown with text as well as colour, no confetti:
  a correct answer gets a check and a short highlight; finishing a module gets one stitched-patch moment.
- **The companion reflects real performance.** Expressions follow answers (streaks, misses, mastery, reviews, time away);
  its memory, energy and appetite come from `companion/vitals.py`, never from a timer.
- **Frames are same-origin only.** `X-Frame-Options: SAMEORIGIN`; the pet frame and pages accept messages only from
  `location.origin`, and the engine runs only its published actions.

## 5. Running and deploying

- Local: see the README quick start (`make setup && make migrate && make run`).
- Production: `docker compose -f deploy/docker-compose.yml up -d` with `QUILT_ENV=trial`, a Postgres
  `QUILT_DATABASE_URL`, a strong `QUILT_SECRET_KEY` and (optionally) `OPENAI_API_KEY` in `.env`.
  Put a TLS reverse proxy (e.g. Caddy) in front.
