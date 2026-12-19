# Quilt — Build Specification for Claude Code

Nov 30, 2026 · @Max

> Paste this whole document to Claude Code as the build brief. It is a specification for a research instrument, not a product. Where this document and ordinary product instinct disagree, this document wins.

## 1. Mission brief

Build **Quilt**: a browser-based Python practice environment that withdraws AI help as a learner proves they no longer need it. Quilt is the measuring instrument for a pre-registered randomised controlled trial, so its correctness requirement is not "the user is happy" but "the manipulation was delivered exactly as specified and every byte of it is reconstructible from the log."

The research claim it tests: existing AI tutors constrain *what* help contains (hints, not solutions). None withdraws help on a schedule tied to demonstrated unaided competence. Three prior evaluations found constrained help makes learners **faster, not better**. Quilt tests whether **withdrawal**, not constraint, is the mechanism that produces durable tool-free skill in non-technical working adults.

The paper currently names the system FADE. **Quilt is the final name**; use it everywhere in code, UI and docs.

### Prime directives — these override any product instinct

1. **Quilt is the independent variable.** All fading state (`u`, `s`, which hint levels exist, whether the gate is open) is computed and stored **server-side only**. The client never computes it, never caches it as truth, and never sends it.
2. **Never reveal the solution to the current problem.** No hint level, no timer, no fallback, no chat turn, no "you've tried hard enough" path. This is the single rule that makes the study new; an app that eventually shows the answer is testing nothing.
3. **Help is available, never delivered.** No hint text appears without a deliberate click. No inline autocomplete, no suggestion-on-pause, no proactive popups.
4. **One codebase, one problem set, one interface.** The four experimental conditions differ *only* by a declarative policy config of about 20 readable lines, which ships in the public repo as the manipulation's ground truth.
5. **The UI never reveals that conditions exist.** No arm name, no "fading", no "your help is being reduced", no comparison to other learners. A participant must be unable to tell they are in a condition.
6. **Everything is logged, append-only, server-stamped, replayable.** Given the event log alone, a script must recompute every `u`, `s` and availability value and get identical numbers. That test is what answers a reviewer asking whether the manipulation was actually delivered.
7. **Simple and inclusive.** It must load and run on a five-year-old laptop on a slow Indian broadband connection. Reliable laptop and broadband are inclusion criteria in the trial, not assumptions.
8. **Minimal.** No file, dependency, table or screen exists unless the trial needs it. This is an instrument, not a product.

## 2. The four conditions

Quilt runs four assistance policies over identical content, so the comparison is between policies and not between products. Implement them as one code path reading one config object — never four branches scattered through the codebase.

| Arm | Help channel | Levels | Fading | Advancement gate |
| --- | --- | --- | --- | --- |
| A Unconstrained | free-form chat, code generation allowed | n/a | none | 3 correct solves (assisted or not) |
| B Constrained | hint ladder | L1–L4, always available | none | see `gate_rule` in §14 |
| C Fading | hint ladder | narrows as competence grows | enforced | see `gate_rule` in §14 |
| D No AI | official Python documentation links only | n/a | n/a | 3 correct solves |

Arm D keeps documentation deliberately. A no-resources condition would be unrealistic and would confound the comparison with a general resource-deprivation effect.

The policy config is the manipulation. Shape it like this:

```json
{
  "A": { "channel": "chat",   "levels": null,          "fading": false, "gate": "any_correct",        "n": 3 },
  "B": { "channel": "ladder", "levels": [1,2,3,4],      "fading": false, "gate": "GATE_RULE",          "n": 3 },
  "C": { "channel": "ladder", "levels": [1,2,3,4],      "fading": true,  "gate": "GATE_RULE",          "n": 3 },
  "D": { "channel": "docs",   "levels": null,          "fading": false, "gate": "any_correct",        "n": 3 }
}
```

Every other behaviour — editor, problem order, salience cue, test runner, logging, progression display — is identical across all four. A diff of the rendered page between Arm B and Arm C must differ only inside the help panel.

## 3. The learning loop and the hint ladder

A learner's loop is: open a problem → write Python → run it → see which checks pass → submit → move on or try again. Help sits beside that loop and is entered only by choice.

### The ladder

Four discrete levels. The learner picks the depth; the system never picks for them and never escalates on its own.

| Level | What it gives | What it must never contain |
| --- | --- | --- |
| L1 Conceptual | the idea this problem is testing, restated in plain words | anything about this learner's code |
| L2 Strategic | a decomposition into sub-steps, in prose | any code |
| L3 Locational | which line or region is wrong, and the category of the error | the correction itself |
| L4 Worked example | a fully worked solution to a structurally similar but **different** problem, plus a self-explanation prompt | the solution to the current problem |

**L4 is the answer to the bottom-out problem.** A tutor needs a way to unstick a learner, and bottom-out hints are known to invite copying. A worked example of a neighbouring problem keeps the unsticking function while forcing the learner to transfer it. Access to L4 is gated behind a self-explanation box: the learner must type a sentence on how the example relates to their problem before the example opens. Store what they type; it is data.

### Deliberate help-seeking

Each level sits behind a one-line confirmation naming what that level gives — for example, *"This points to the line that's wrong. Open it?"* This makes clicking through levels a deliberate act rather than a reflex, which directly targets the documented pattern of learners clicking to the deepest hint without reading. Log the confirmation shown, the decision, and the dwell time before it.

### The salience cue, not a delivery

After **20 seconds of no edit, no run and no keystroke**, the help control becomes visually more prominent — a calm change in weight or a soft outline, never a popup, never motion that pulls the eye away from the editor, never any hint text. Record the moment the cue fires and the latency from cue to click (or to no click). A pause is usually thinking, not being stuck, so interrupting it is the exact harm this design avoids.

### Arm A's channel

Arm A gets a free-form chat that may produce code — it is the realistic "learner with ChatGPT open" condition. Log every prompt and response in full, and compute a **shepherding index**: repeated prompt reformulations within one problem with no intervening edit to the learner's own code. Arm A has no ladder and no fading.

## 4. The fading engine

This is the one novel mechanism in the study, so it is specified here tightly enough to be replicated or refuted. Implement it as a **pure function** with no I/O: `(concept_state, event) -> concept_state`. Everything else calls it.

### State

Per learner, per concept, two counters:

- `u` — cumulative unassisted correct solves. **Controls which hint levels exist.**
- `s` — current consecutive unassisted-solve streak. **Controls the gate.**

A solve is **unassisted** if the learner requested no hint level between opening the problem and the submission that passed. One hint request anywhere in that window makes the solve assisted, however late it came.

Resolve these edge cases explicitly in code and in a comment:

- Reopening a problem does **not** reset its assisted flag. The flag is per problem per learner, sticky once set, cleared only if the learner has never requested help on it.
- A failed submission does not end the window; the window runs from first open to the first passing submission.
- A hint requested and then dismissed unread still counts as assisted. Availability is what is manipulated, so taking it is the event.

### Availability narrows on `u`

| `u` | Levels available |
| --- | --- |
| 0 | L1 L2 L3 L4 |
| 1 | L1 L2 L3 |
| 2 | L1 L2 |
| 3 or more | L1 only |

Narrowing is **monotone**: breaking a streak never restores a level the learner has already passed beyond. Availability keys on `u`; the gate keys on `s`.

**Trap-state resolution.** At `u >= 3` with `s < 3` the learner has worked past the deep help but has not yet strung three clean solves together. The paper's table implies no help at all here, which would strand them. The specification is therefore: **L1 remains available at every value of `u`.** L1 only restates the concept and says nothing about their code, so it cannot leak a solution, and it keeps a floor under the experience.

### The mercy rule

Monotone narrowing can trap a learner who hits a genuinely harder problem late in a concept. So:

> If a learner submits **3 consecutive failing attempts** on one problem while nothing deeper than L2 is available, reopen **one level deeper, for that problem only.**

The reopening is logged as `mercy_fired`, and that solve is recorded as **assisted** even if no further hint is opened. Expected trigger rate is around 11% of problems in Arm C; the pilot calibrates it. Without this rule Arm C risks measuring frustration rather than fading.

### Pool exhaustion

The gate needs three consecutive clean solves, so a concept needs more problems than the gate requires. **Provision at least 8 problems per concept**, not 6: a learner who takes hints on the first three has `u = 0` with three left and must then go three-for-three perfectly. If a learner exhausts the pool without opening the gate, advance them, record `gate_forced = true`, and treat that concept as not mastered in analysis. Never loop a learner back through problems they have already solved.

### What fading is not

- **Not difficulty escalation.** Problems within a concept are matched on the difficulty rubric and served in random order per participant.
- **Not a time limit.** No countdown, no timer anywhere in the UI.
- **Not an eventual reveal.** There is no path, at any `u`, after any number of failures, to the solution of the current problem. An earlier design had a timed reveal; it was removed because a guaranteed eventual answer teaches the learner to wait.

### Reference implementation

```python
MAX_LEVEL_BY_U = {0: 4, 1: 3, 2: 2}   # u >= 3 -> 1
GATE_STREAK = 3
MERCY_FAILS = 3

def levels_available(st, policy):
    if not policy.fading:
        return policy.levels
    cap = MAX_LEVEL_BY_U.get(st.u, 1)
    if st.mercy_open_for == st.current_problem_id:
        cap = min(cap + 1, 4)
    return [lv for lv in policy.levels if lv <= cap]

def on_pass(st, assisted):
    if assisted:
        st.s = 0
    else:
        st.u += 1
        st.s += 1
    st.mercy_open_for = None
    st.consecutive_fails = 0
    return st

def on_fail(st, policy):
    st.consecutive_fails += 1
    if (policy.fading
            and st.consecutive_fails >= MERCY_FAILS
            and max(levels_available(st, policy), default=0) <= 2
            and st.mercy_open_for is None):
        st.mercy_open_for = st.current_problem_id
        emit('mercy_fired', problem=st.current_problem_id)
    return st
```

Write unit tests over synthetic event sequences covering: three clean solves in a row; a clean-clean-assisted-clean sequence; mercy firing then the solve being marked assisted; `u >= 3` with `s = 1`; pool exhaustion; and a learner who opens a hint after two failed submissions.

## 5. Architecture and stack

The browser is a thin client: it edits, runs Python locally for speed, and asks. Every decision the trial depends on happens on the server.

&#91;embedded content: Quilt architecture · browser asks, server decides, log remembers\]

Pyodide in a Web Worker gives instant feedback and costs no server CPU, but its result is never authoritative — the same tests re-run server-side on submit, and only that result moves `u` and `s`. This split is what makes the manipulation tamper-resistant while keeping the feel of a fast local editor.

### Stack

- **Backend** — FastAPI, SQLAlchemy, Alembic. SQLite locally, Postgres for the trial.
- **Frontend** — Jinja2 server-rendered templates, CodeMirror 6, vanilla JavaScript. No front-end framework; see the performance budget in §11.
- **Client execution** — Pyodide in a terminable Web Worker, so an infinite loop kills the worker rather than the learner's session.
- **Server execution** — a sandboxed subprocess with a wall-clock timeout, a memory cap and no network, running the same test suite as the client.
- **LLM** — one provider wrapper, one method, an injectable stub for tests.
- **Deploy** — local for the pilot; one small VPS for the trial, with a nightly encrypted database backup off-box. The identifier store lives separately from the study database.

## 6. Data model

SQLite locally, Postgres for the trial, identical schema. Use SQLAlchemy models and Alembic migrations from the first commit — the schema will change during the pilot and the trial must not.

| Table | Key columns |
| --- | --- |
| `participants` | `id`, `code` (login handle, no name), `arm_code` (P1–P4), `stratum`, `consented_at`, `withdrawn_at`, `post_study_unlocked` |
| `identities` | `participant_id`, name, email — **separate database or separate encrypted file**, linked only by a key held apart |
| `assignments` | `participant_id`, `arm_code`, `block_id`, `allocated_at`, `source_file_hash` |
| `concepts` | `id`, `order_index`, `slug`, `display_name` |
| `problems` | `id`, `concept_id`, `prompt_md`, `starter_code`, `reference_solution`, `tests_json`, `kc_count`, `ref_solution_lines`, `has_edge_case`, `pilot_solve_rate` |
| `sessions` | `id`, `participant_id`, `ordinal`, `started_at`, `ended_at`, `active_seconds` |
| `attempts` | `id`, `participant_id`, `problem_id`, `session_id`, `opened_at`, `submitted_at`, `passed`, `assisted`, `mercy_used`, `code_text`, `run_count`, `tests_passed`, `tests_total` |
| `concept_state` | `participant_id`, `concept_id`, `u`, `s`, `consecutive_fails`, `mercy_open_for`, `max_level`, `gate_opened_at`, `gate_forced` |
| `hints` | `id`, `attempt_id`, `level`, `source` (`cached` / `live`), `confirm_shown_at`, `opened_at`, `filter_triggered`, `regenerated`, `downgraded_to`, `self_explanation_text`, `body_hash` |
| `chat_turns` | `id`, `attempt_id`, `role`, `content`, `token_count` — Arm A only |
| `events` | `id`, `participant_id`, `server_ts`, `client_ts`, `type`, `payload_json` — **append-only, never updated or deleted** |
| `assessments` | `id`, `participant_id`, `kind` (`pre` / `immediate` / `delayed`), `form_id`, `started_at`, `submitted_at`, `auto_score`, `rater_score`, `final_score`, `predicted_score` |
| `assessment_items` | `assessment_id`, `item_id`, `code_text`, `auto_pass`, `rubric_points` |
| `self_report` | `participant_id`, `instrument`, `wave`, `item_key`, `value` |
| `external_use` | `participant_id`, `session_id`, `self_reported_use`, `large_paste_count` |

Three constraints on this schema that matter more than they look:

1. **`events` is the source of truth.** `concept_state` is a materialised cache of it. A replay script must rebuild `concept_state` from `events` and match row for row; make that an automated test, not a manual check.
2. **`arm_code` is a neutral label.** Store `P1`–`P4`. The map from `P1` to "Unconstrained" lives in a file outside the application, so blinded analysis is mechanically enforced rather than promised.
3. **`assignments` is imported, never generated.** The randomisation script is run by someone not involved in delivery; Quilt loads its output as a sealed table and records the file's hash. The app must have no code path that can assign an arm.

## 7. Hint generation and guardrails

**Pre-generate L1, L2 and L4 offline, before the trial opens, and have a human review every one.** They depend only on the problem, not on the learner's code, so there is no reason to generate them live. Store them as reviewed content in the `problems` table or as versioned YAML beside it.

This is the highest-leverage decision in the build. It removes LLM variance from three of the four hint levels, removes almost all guardrail-leakage risk, cuts running cost to near zero, makes the manipulation exactly reproducible by anyone replicating the study, and means a provider outage cannot corrupt a live session.

**Only L3 needs a live call**, because it must point at the learner's own code. Cache it on `(problem_id, sha256(normalised_code))` so identical code never costs a second call and two learners with the same mistake get the same hint.

### The guardrail filter

Every generated L3 passes through a post-generation filter before it reaches the learner:

1. Reject if the response contains any executable Python statement that matches the current problem's solution structure — compare ASTs, not strings, after stripping comments and normalising names.
2. Reject if it contains a fenced code block of more than one line.
3. On rejection: regenerate once. On a second rejection: **downgrade silently to L2** and serve the reviewed L2 text.
4. Log every rejection with `filter_triggered`, the rejected text, and the reason. Report the trigger rate in the paper; the pilot calibrates the expectation.

### Provider layer

Wrap the model behind one interface with a single `generate(level, problem, code) -> str` method, so the provider is swappable and a stub can be injected in tests. Log every prompt and response locally with the participant's code, never their name. Send no participant identifier to the provider. Set a hard timeout; on failure, serve the reviewed L2 and log `provider_failed` — a learner must never see an error screen because a model was slow.

### Arm A's chat

Arm A uses the same provider wrapper with **no guardrail filter and no ladder** — that is the condition. Apply only a system prompt that keeps it on Python and on task. Log every turn in full; it is the raw material for the shepherding index.

## 8. Telemetry and derived measures

Every measure the paper promises must fall out of the log without a manual step. Emit these event types, each with a server timestamp, the participant code, the session, the problem and a JSON payload:

`session_start` · `session_end` · `problem_open` · `edit` (debounced, with a character delta, never full keystrokes) · `run` · `test_result` · `submit` · `pass` · `fail` · `idle_start` · `idle_end` · `salience_cue` · `hint_confirm_shown` · `hint_confirm_declined` · `hint_request` (with level) · `hint_shown` · `self_explanation_submitted` · `mercy_fired` · `level_closed` · `gate_opened` · `gate_forced` · `concept_start` · `concept_complete` · `chat_prompt` · `chat_response` · `paste` (with size and whether editing preceded it) · `window_blur` · `window_focus` · `provider_failed` · `filter_triggered`

Client timestamps may be stored alongside but never used for ordering. The server clock is authoritative.

### Derived measures to compute in the export pipeline

| Measure | How |
| --- | --- |
| Unassisted solve rate per concept | passing attempts with `assisted = false` over all passing attempts |
| Hint depth profile | distribution of requested `level` per learner per concept |
| Pre-submission hint latency | seconds from last `hint_shown` to the next `submit`; a proxy for help abuse |
| Help avoidance | latency from `salience_cue` to `hint_request`, with no-click treated as censored |
| Deliberation rate | `hint_confirm_declined` over `hint_confirm_shown` |
| Shepherding index | `chat_prompt` reformulations within one attempt with no intervening `edit` — Arm A |
| Straying | failed attempts following a `chat_response` whose code the learner pasted |
| Time to first unassisted solve | per concept, from `concept_start` |
| Error-pattern profile | category of failing test or exception per attempt, grouped by concept |
| Active time | sum of inter-event gaps under a 120-second cap, not wall-clock |

The error-pattern profile matters for the stated goal of understanding how fading affects learners who make many mistakes. Classify each failure into a small fixed taxonomy — syntax, name error, type error, off-by-one, wrong branch, infinite loop, wrong output format — and store the class on the attempt. Keep the taxonomy in one file so it can be reported and revised in one place.

### Export

One command writes one file per table as CSV and Parquet, with a generated codebook listing every column, its type and its definition. Arms appear as neutral codes. This command is what produces the OSF dataset, so build it in Phase 1 and run it every week — an export pipeline written after data collection always loses something.

## 9. Assessment module

Three tests, built from one blueprint, served by one module that shares nothing with the practice environment except the editor component.

| Test | When | Shape |
| --- | --- | --- |
| Pre-test | Week 0, before onboarding | 8 items, 30 minutes, tool-free; also the screening cut at 40% and the stratification variable |
| Immediate post-test | Week 4, after session 6 | parallel form, tool-free |
| **Delayed post-test** | **Week 6, 14 days after session 6** | **the primary outcome**: 10 items, 45 minutes, scored 0–30, tool-free |

The three forms are parallel: same concept coverage, same difficulty blueprint, different surface contexts, counterbalanced across participants. Items on the delayed test are **transfer** items — same concepts, different surface story from anything practised. The pilot reports form equivalence as a correlation between forms.

### No-help mode

In assessment mode the application must hard-disable, server-side as well as in the UI: all hint channels, the chat, documentation links, autocomplete, linting, inline error hints, and the run-tests feedback beyond a plain pass or fail count. The editor is a plain text editor with syntax highlighting and nothing else. Build this as a separate route with its own template, not a flag on the practice page — a flag will leak.

### Proctoring telemetry, honestly labelled

The paper says "locked browser". A web application cannot deliver that, so either adopt Safe Exam Browser for the delayed test or soften the claim to what Quilt actually does. What Quilt does:

- Request fullscreen on start; log every `window_blur`, `window_focus` and visibility change with duration.
- Log every paste, its size, and whether any editing preceded it.
- Record total and per-item time.
- Flag sessions with blur time over a threshold for the analyst's attention, never auto-exclude.

Treat this as a **measured and adjusted-for contaminant, not an eliminated one**, and say so in the paper. It biases the study toward the null, which is the safe direction.

### Scoring

Automated test cases produce `auto_score`. A blinded human rater scores partial credit against a published rubric, receiving de-identified submissions with no arm label and no participant code — build a rater view that serves submissions in random order. 20% are double-scored for a reliability statistic.

### Calibration

Immediately before and immediately after each test, ask one question: *"Out of 30, what do you think you'll score?"* / *"...did you score?"* Store both. The gap between predicted and actual is a pre-specified confirmatory outcome, and it is the second route to a publishable finding if raw scores come out level.

## 10. UI and engagement design

The design problem is specific: **withdrawal must feel like something being earned, not something being taken away.** Adult learners under career pressure will drop out if Quilt reads as punitive, and differential dropout between Arms B and C would damage the primary contrast. Every choice below exists to serve that, inside the constraint that the interface must be identical across arms apart from the help panel.

### Layout

Two panes on desktop, stacked on mobile. Problem statement left at a comfortable reading measure; editor right, filling the height; results in a strip under the editor. The help control sits at the **bottom of the problem pane**, away from the editor — so it is reachable but never in the path of the eye while writing code. Help opens as a **slide-over panel over the problem pane only**, never covering the editor, so the learner can read a hint and type at the same time. Never a chat sidebar in the ladder arms: a persistent chat box invites the prompt-reformulation loop the study is trying to avoid.

### The independence meter — the central engagement device

This replaces any notion of "locked hints". Show four small rungs beside the concept name, and describe them as capability gained, not help lost.

| State | What the learner sees |
| --- | --- |
| `u = 0` | four hollow rungs · **"Working with support"** |
| `u = 1` | one filled · **"You solved one on your own"** |
| `u = 2` | two filled · **"Two on your own — you're close"** |
| `u >= 3`, `s < 3` | three filled · **"Three solved alone. Three in a row opens the next topic."** |
| gate open | four filled, a quiet single-colour fill · **"You can do this one unaided."** |

The rungs fill as `u` rises. **Never animate a rung emptying, never grey out a level with a padlock, never show a level that no longer exists.** A level that has closed simply is not in the panel. The learner is told what they have, never what has been removed.

This display is identical in Arms B and C in structure and wording; in B the rungs still fill as unassisted solves accumulate, they just gate nothing. That keeps the arms visually indistinguishable while remaining truthful in both.

### The help panel

Available levels appear as a short vertical list, each with a one-line description of what it gives. Clicking a level shows the confirmation line, then the content. L4 shows the self-explanation box first, with a submit that enables once a sentence is typed. The panel closes with Escape and remembers nothing between problems.

The salience cue after 20 seconds idle is a change in the help control's **weight and border**, plus a very slow one-time opacity settle. No bounce, no pulse loop, no colour alarm, no tooltip, no sound. Respect `prefers-reduced-motion` by changing weight only.

### Failure framing

This is where an anxious adult learner is lost or kept. Never a red wall of traceback.

- Show **"2 of 4 checks passing"** with a small segmented bar, the passing segments filled.
- Show the first failing check as *what was expected* versus *what came back*, in plain language, with the raw exception available behind a "show details" toggle for those who want it.
- Never the words *wrong*, *failed*, *error*, *incorrect* in the primary line. Use *not yet*, *doesn't match yet*, *this check is still open*.
- After a failed submit, keep the learner's code exactly as it is and put the focus back in the editor at the line the check points to.

### Concept journey

One screen showing the 10 concepts in their prerequisite order as named cards — *Variables*, *Conditionals*, *Loops*, *Lists*, *Dictionaries*, *Functions*, *Reading files*, *Handling errors*, and so on. Each card carries its independence rungs and nothing else. Completed concepts fill with a quiet single colour. This is the full extent of the gamification: **named levels and visible progression only.** The meta-analytic evidence is that levels reliably affect programming learning while badges, points, avatars and leaderboards do not, so none of those are built.

### Session shape

Sessions are 50 minutes, self-scheduled. Show elapsed time as a thin unobtrusive arc, **never a countdown** — a countdown manufactures the time pressure the design is trying to keep out. At the soft end of the session, offer a clear stopping point: *"That's your session for today — you solved 4 problems, 2 of them unaided."* Let them continue if they want, and log where the soft boundary fell.

Open each session with a single sentence of continuity — what concept they are on and what they did last time — and then get out of the way. No dashboard, no streak counter, no "you haven't been here in 3 days" guilt.

### Work-relevant framing

Problems are framed in the target population's own contexts — survey data, spreadsheets, indicator calculations, monthly reports — not the games and animations typical of CS1 material. For a policy analyst or an operations manager, a problem about cleaning a column of survey responses is the difference between an exercise and their actual job.

## 11. Accessibility, performance and microcopy

### Inclusion is a requirement, not a nicety

Participants are working adults on their own laptops and home broadband across India. If the app is heavy, Arm C's dropout gets confounded with frustration at the software.

- Base font 16px, line length capped around 70 characters, contrast ratio at least 4.5:1 in both themes.
- Usable from 320px wide. Fully keyboard-navigable; every control reachable by tab, help openable without a mouse.
- Never carry meaning by colour alone — the independence rungs use fill *and* a count; check results use shape *and* a label.
- Respect `prefers-reduced-motion` and `prefers-color-scheme`. Ship a dark theme.
- Screen-reader labels on the independence meter, the help levels and the check results.

### Performance budget

- First meaningful paint under 1.5 seconds on a throttled 3G profile.
- No front-end framework bundle. Server-rendered Jinja2 templates plus CodeMirror 6 and a small amount of vanilla JavaScript.
- Lazy-load Pyodide after first paint with a visible but non-blocking loader; the page must be readable and the editor typable before Python is ready.
- Autosave the editor to the server every few seconds and on blur. A learner who loses their connection mid-problem must find their code waiting, not gone. This is a dropout risk, so treat it as a validity feature.

### Microcopy rules

The interface's language carries the whole framing. Enforce these as a reviewed word list.

| Never write | Write instead |
| --- | --- |
| Hint locked / unavailable | *(nothing — the level is simply absent)* |
| Help reduced / removed / withdrawn | You solved two on your own |
| Fading, level 3 of 4, your condition, this arm | *(never appears)* |
| Wrong / incorrect / failed / error | Not yet · doesn't match yet · still open |
| You should have / you forgot to | This check expects X; it got Y |
| Other learners / average / rank | *(never appears)* |
| Try harder / you can do better | *(never appears)* |
| Loading Python… (blocking) | You can start reading — the runner is warming up |

Two absolute bans worth repeating because a well-meaning implementation will reach for both: **no padlock iconography anywhere**, and **no message that explains the fading rule to the learner.** The learner experiences earned independence; they are never told a policy is operating on them.

## 12. Build phases and acceptance tests

Build in this order. Each phase ends when its acceptance test passes. Do not start a phase before the one above it is green.

| Phase | Build | Acceptance test |
| --- | --- | --- |
| **0 Content** | 10 concepts, 8+ problems each: prompt, starter code, reference solution, test suite, rubric scores, plus reviewed L1/L2/L4 text per problem | every problem's reference solution passes its own tests; two reviewers agree the L1–L4 text leaks no solution |
| **1 Core loop** | code login, problem view, CodeMirror, Pyodide worker, server-side authoritative grading, attempt and event logging — **this is Arm D** | a participant completes a concept end to end; the event log alone reconstructs every attempt |
| **2 Ladder** | hint ladder, confirmation lines, L4 self-explanation gate, guardrail filter, L3 cache — **this is Arm B** | the filter rejects a planted solution-leaking generation and downgrades to L2; no level ever returns the current solution |
| **3 Fading** | the pure fading function, mercy rule, salience cue, independence meter — **this is Arm C** | the unit suite in §4 passes; a replay script rebuilds `concept_state` from `events` and matches row for row |
| **4 Chat** | Arm A's free-form chat, full turn logging, shepherding index | a rendered-page diff between Arm B and Arm C differs only inside the help panel |
| **5 Assessment** | three parallel forms, no-help mode as a separate route, proctoring telemetry, blinded rater view | help cannot be reached in assessment mode by URL, keyboard, console or API call |
| **6 Export** | one-command CSV and Parquet export, generated codebook, neutral arm codes | the export runs from a cold clone and produces a codebook with no column undefined |
| **7 Pilot** | run 12 participants end to end | observed solve rate near 70%; mercy and filter trigger rates recorded; form equivalence computed; session length confirmed at 50 minutes |

### Repo layout

```
quilt/
  app/
    main.py              # FastAPI app, routes only
    policy.py            # the 4-arm config — the manipulation, kept small and readable
    fading.py            # the pure fading function, no I/O
    grading.py           # server-side sandboxed test runner
    hints.py             # ladder, cache, guardrail filter
    llm.py               # provider wrapper behind one interface
    events.py            # append-only emitter
    models.py            # SQLAlchemy models
    assess/              # separate assessment routes and templates
    templates/
    static/
  content/
    concepts/            # one YAML per concept: problems, tests, reviewed hint text
  scripts/
    randomise.py         # run externally; emits the sealed allocation table
    replay.py            # rebuild concept_state from events and diff
    export.py            # dataset + codebook
  tests/
    test_fading.py       # the synthetic event sequences from §4
    test_guardrail.py
    test_replay.py
    test_no_help_mode.py
```

Keep `fading.py` and `policy.py` short enough that a reviewer can read both in five minutes. They are the parts of this codebase that will be scrutinised.

## 13. Out of scope — do not build these

Each exclusion is a validity requirement, not a deferral. If a future version wants them, that is after the trial.

| Do not build | Why |
| --- | --- |
| Any path to the current problem's solution | destroys the core manipulation |
| A timer, countdown or auto-reveal | a guaranteed eventual answer teaches waiting |
| Proactive or inline hints, autocomplete, AI code completion | the Interruption harm the design is built to avoid |
| Client-side fading state as truth | makes the independent variable editable from the console |
| Badges, points, streaks, leaderboards, avatars | only levels show a reliable effect; the rest add noise and a confound |
| Social features, cohorts, peer comparison, discussion | introduces an uncontrolled variable mid-trial |
| Email or push nudges beyond the scheduled session reminder | differential engagement pressure across arms |
| Difficulty adaptation of any kind | problems are difficulty-matched by design; adaptation confounds fading with escalation |
| An admin dashboard showing arm labels | breaks analysis blinding |
| Accounts with names, passwords or emails in the app database | identifiers stay in a separate store |
| A mobile app, offline mode, multi-language UI | scope the trial does not need |
| Teacher, cohort or org features from the earlier DISCOM plan | different product, different time |

One more: **do not refactor the arms into four code paths.** The moment Arm C has its own template or its own route, the claim that only the policy differed becomes unverifiable.

## 14. Open decisions — build them as switches

Four design questions are not settled. Expose each as a config value with the default below, so the build does not block and the pilot can test both settings.

### `gate_rule` — the one that affects the paper's main claim

As the protocol stands, Arm C differs from Arm B in **two** ways: hint availability narrows, *and* the advancement criterion is stricter (3 unassisted correct versus 3 correct). Arm C learners therefore attempt more problems and spend more time per concept. A C > B result would be attributable to extra practice as readily as to withdrawal, which undercuts the claim that the design isolates fading.

| Setting | Behaviour |
| --- | --- |
| `yoked` **(default)** | both B and C advance on `s >= 3` consecutive unassisted solves; **only hint availability differs** |
| `as_protocol` | B advances on 3 correct, C on 3 unassisted correct — the current paper text |

Build `yoked` as the default and keep `as_protocol` available. If the protocol stays as written, the paper must concede the confound in the limitations rather than claim a clean isolation.

### `problems_per_concept`

Default **8**, not the 6 in the protocol. See §4 on pool exhaustion. Update the paper's content-design parameter to match whatever the pilot supports.

### `l1_floor`

Default **true** — L1 stays available at every value of `u`, as §4 specifies. Setting it false reproduces the protocol's literal table and its trap state; it exists only so the difference can be documented.

### `idle_salience_seconds`

Default **20**. The pilot should report the observed distribution of pause lengths before this is fixed; a threshold shorter than genuine thinking time would re-introduce the Interruption harm by the back door.

### Two things to settle outside the build

1. **Power.** For d = 0.40 at α = 0.05 two-sided and 80% power, a two-sample t-test needs about 99 per group; ANCOVA with a pre-test correlation of r = 0.55 reduces that by (1 − r²) = 0.70, giving roughly **69 per arm**, not 60. At n = 60 the study runs at about 74% power. Either raise the target to 70 per arm (280 enrolled, about 400 recruited at 30% attrition) or state 74% honestly. Also: 240 ÷ 0.70 = 343, not the 336 in the appendix, and the illustrative n analysed in §12.1 totals 219, which is inconsistent with both the 30% attrition assumption and the 63–74% retention in §12.3.
2. **Dose.** Six 50-minute sessions is five hours to cover variables through error handling, for learners with under 200 lines of code. Floor effects on a tool-free transfer test are a live risk. The pilot's observed solve rate is the early warning; if it comes in well under 70%, either cut concepts or add sessions before the trial, not during it.
