# Quilt: common tasks. Run `make help`.
PY      := .venv/bin/python
PORT    ?= $(shell grep -E '^QUILT_PORT=' .env 2>/dev/null | cut -d= -f2 | tr -d ' ' || echo 8765)
HOST    ?= $(shell grep -E '^QUILT_HOST=' .env 2>/dev/null | cut -d= -f2 | tr -d ' ' || echo 127.0.0.1)

.PHONY: help setup env migrate dev-data run check-content test replay export judge-sample schedule pets ports editor

help:            ## list targets
	@grep -E '^[a-z-]+:.*##' Makefile | sed 's/:.*## /\t/'

setup:           ## create .venv (Python 3.12) and install dependencies
	uv venv --python 3.12 .venv
	uv sync
	@test -f .env || (cp .env.example .env && $(PY) -c "import secrets,re,pathlib;p=pathlib.Path('.env');p.write_text(p.read_text().replace('QUILT_SECRET_KEY=change-me','QUILT_SECRET_KEY='+secrets.token_urlsafe(48)).replace('QUILT_LLM_PROVIDER=openai','QUILT_LLM_PROVIDER=stub'))" && echo "created .env (LLM provider: stub; add OPENAI_API_KEY and set QUILT_LLM_PROVIDER=openai to use OpenAI)")
	@mkdir -p var/uploads secrets

migrate:         ## apply database migrations (alembic upgrade head)
	@mkdir -p var
	$(PY) -m alembic upgrade head

dev-data:        ## DEV ONLY: seed demo learners
	$(PY) scripts/dev_setup.py

check-content:   ## Phase 0: every reference solution passes, no reviewed hint leaks
	$(PY) scripts/check_content.py

test:            ## run the test suite
	$(PY) -m pytest

replay:          ## reconstruct a session incl. assistance turns: make replay S=<session_id>
	$(PY) scripts/replay.py $(S)

export:          ## tidy CSVs + generated data dictionary to exports/<date>
	$(PY) scripts/export.py

judge-sample:    ## stratified sample of judged responses for human coding
	$(PY) scripts/export_judge_sample.py

schedule:        ## reminder emails + arm-integrity check (run from cron)
	$(PY) scripts/schedule.py

pets:            ## re-render companion thumbnails from the 3D engine (server running; needs Node + Chrome)
	cd tools/pets && npm install --no-audit --no-fund --silent
	node tools/pets/render_stills.mjs var/pet-renders
	uv run --with pillow python tools/pets/prepare_pets.py var/pet-renders

ports:           ## show whether the configured port is free
	@if lsof -nP -iTCP:$(PORT) -sTCP:LISTEN >/dev/null 2>&1; then echo "port $(PORT) is IN USE:"; lsof -nP -iTCP:$(PORT) -sTCP:LISTEN; else echo "port $(PORT) is free"; fi

run: ports       ## start Quilt at http://HOST:PORT
	@echo "Quilt: http://$(HOST):$(PORT)"
	$(PY) -m uvicorn app.main:app --host $(HOST) --port $(PORT) --reload --reload-dir app --reload-dir content

editor:          ## rebuild the vendored CodeMirror bundle (needs Node; rarely needed)
	./tools/editor/build.sh
