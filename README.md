<p align="center"><img src="assets/brand/quilt-lockup.png" alt="Quilt" width="360"></p>

<p align="center"><b>A modern way to learn Python for all your basic needs.</b><br>
Bite-sized challenges, a companion who explains a little more each time you ask, and questions that match your level.</p>

---

## What it does

- **Learn by doing.** One small Python question at a time: predict the output, trace values, write or fix code, explain it in your own words.
- **Help that adapts.** Worked examples → fill-the-gaps → hints → questions → on your own. Help steps back as you master each concept.
- **A 3D companion.** Cat, dog, rabbit, robot, owl or panda: real-time 3D pets with twelve expressions that follow how you're doing (a streak, a run of misses, a mastered topic, reviews that are due, time away). It stays in its own lane below your work (never on top of it) and nudges you when you're stuck, but it **never gives the exact answer**. Drag it, hide it, rename it or switch it any time; the pet page has its own study room.
- **Fast to get around.** Press <kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>K</kbd> to jump to any page or module, <kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>Enter</kbd> to check an answer, <kbd>?</kbd> for all shortcuts. A daily-goal ring tracks today's practice.
- **Day and night.** Liquid-glass surfaces and a lunar-eclipse theme switch: the moon slides across the sun and night spreads across the page.
- **A Progress dashboard.** Today's goal, topics due for review, a six-month activity calendar, milestones earned from real work, and a quilt where every topic is a patch that fills as it sticks.
- **Focus mode.** <kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>.</kbd> on the learning screen hides everything but the question and your answer.
- **Preferences.** Light, dark or match your device; show or hide your companion; start lessons in focus mode.
- **11 modules, 50 topics, 560 practice questions (about 64 hours).** From "how code runs" to automating real work, reading AI-generated code and working like a project owner, plus a final project. Every topic has a short lesson and an explain-it-back check, and every module has three rotating checkpoint variants.

## Quick start

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
make setup      # .venv + dependencies + a .env with a fresh secret key
make migrate    # create the local SQLite database (var/quilt.db)
make dev-data   # optional: demo learners a@demo.quilt, b@demo.quilt, c@demo.quilt (password: quilt-demo-pass)
make run        # http://127.0.0.1:8765
```

**AI marking and the companion chat** run on a small local model by default (`QUILT_LLM_PROVIDER=local`, through
[Ollama](https://ollama.com); install it, then `ollama pull qwen3.5:9b`). Nothing leaves the machine and no key is needed.
On a server you can switch to the hosted API: set `QUILT_LLM_PROVIDER=openai` and put the key in `OPENAI_API_KEY` in `.env`,
the one place it lives. Learners never see which provider is in use. If no model can be reached, Quilt keeps working with
authored hints and a built-in marker.

## Common commands

| Command | What it does |
|---|---|
| `make test` | Run the test suite (45 tests) |
| `make check-content` | Validate every question: reference solutions pass, no hint gives the answer away |
| `python scripts/simulate_cohort.py` | End-to-end run of simulated learners against a running server |
| `make pets` | Re-render the companion thumbnails from the 3D engine (server running; Node + Chrome) |
| `make export` | CSV export to `exports/<date>/`: a per-learner summary, a per-topic summary, every record behind them, and a data dictionary. Everyone except closed and test accounts; names and emails are in `learner_contact.csv` only |
| `make editor` | Rebuild the bundled code editor (needs Node; rarely needed) |

## Documentation

- **[Tech stack & project structure](docs/TECH_STACK_AND_STRUCTURE.md)**: how Quilt is built, where everything lives, how a question flows through the system.
- [Brand assets](assets/brand/README.md): logo files and colours.
- [Companions](assets/pets/README.md): the 3D pets and when each expression appears.
- [Archived content](content/archive/README.md): v1 lesson material kept for future modules.

## Security

Secrets live only in `.env` (gitignored). An API key, when one is used, stays server-side and never reaches the browser.
The export keeps names and emails in one separate file (`learner_contact.csv`), linked by `pseudo_id`. Passwords and IP addresses are never exported.
