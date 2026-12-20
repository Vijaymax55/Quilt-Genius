<p align="center"><img src="assets/brand/quilt-lockup.png" alt="Quilt" width="360"></p>

<p align="center"><b>A modern way to learn Python for all your basic needs.</b><br>
Bite-sized challenges, a companion who nudges instead of telling, and help that fades as you get stronger.</p>

---

## What it does

- **Learn by doing.** One small Python question at a time: predict the output, trace values, write or fix code, explain it in your own words.
- **Help that adapts.** Worked examples → fill-the-gaps → hints → questions → on your own. Help steps back as you master each concept.
- **A companion pet.** Cat, dog, rabbit, bot or muse. It walks beside you on the question screen, cheers when you're right and nudges you when you're stuck, but it **never gives the exact answer**. The pet page has a 3D room.
- **Visible progress.** Module and concept progress, "3 in a row" streaks, coins, sparkles and checkpoints.
- **10 modules, 40 topics, 227 questions.** From "how code runs" to automating real work and reading AI-generated code, plus a final project.
- **Optional research study.** Signed-in learners are invited, in a small corner card, to join a study on how well Quilt helps people learn. Only people who join are used for research.

## Quick start

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
make setup      # .venv + dependencies + a .env with a fresh secret key
make migrate    # create the local SQLite database (var/quilt.db)
make dev-data   # optional: demo learners a@demo.quilt, b@demo.quilt, c@demo.quilt (password: quilt-demo-pass)
make run        # http://127.0.0.1:8765
```

Add `OPENAI_API_KEY` to `.env` for AI marking of explanations and the companion chat. Without it, Quilt runs fully
offline with authored hints and a built-in marker.

## Common commands

| Command | What it does |
|---|---|
| `make test` | Run the test suite (45 tests) |
| `make check-content` | Validate every question: reference solutions pass, no hint gives the answer away |
| `python scripts/simulate_cohort.py` | End-to-end run of simulated learners against a running server |
| `make pets` | Rebuild the companion SVGs from `content/pets.yaml` |
| `make export` | Research export (study participants only) to `exports/<date>/` |
| `make editor` | Rebuild the bundled code editor (needs Node; rarely needed) |

## Documentation

- **[Tech stack & project structure](docs/TECH_STACK_AND_STRUCTURE.md)**: how Quilt is built, where everything lives, how a question flows through the system.
- [Brand assets](assets/brand/README.md): logo files and colours.
- [Archived content](content/archive/README.md): v1 lesson material kept for future modules.

## Security

Secrets live only in `.env` (gitignored). The OpenAI key is used server-side only and never reaches the browser.
The research export never includes names, emails, passwords or IP addresses.
