# SPDX-License-Identifier: AGPL-3.0-or-later
# Studio: common commands. Run from the repo root.
# The API reads the repo-root .env; see docs/technical.md for the variables.

API := cd apps/api &&
WEB := cd apps/web &&
POOLS ?= llm,gen,render
API_PORT ?= 8000

.PHONY: setup dev dev-api dev-web worker worker-llm migrate test test-api gen-api seed

setup:  ## one-time: readable `git diff` for library/*.sqlite (see library/README.md)
	git config diff.sqlite3.textconv scripts/sqlite-textconv

dev:  ## how to run the app for development (three terminals)
	@echo "Terminal 1: make dev-api    (API on http://localhost:$(API_PORT), migrates first)"
	@echo "Terminal 2: make dev-web    (web on http://localhost:3000, proxies /api to the API)"
	@echo "Terminal 3: make worker     (background jobs, pools: $(POOLS))"

dev-api: migrate
	$(API) uv run uvicorn studio.main:app --reload --port $(API_PORT)

dev-web:
	$(WEB) pnpm dev

worker:
	$(API) uv run python -m studio.worker --pools $(POOLS)

worker-llm:  ## the LLM pool on the host, where `claude` is signed in
	$(API) uv run python -m studio.worker --pools llm

migrate:
	$(API) uv run alembic upgrade head

test: test-api test-redteam

test-api:
	$(API) uv run pytest

REDTEAM_BASE ?= HEAD
test-redteam:  ## agent-security red-team cases by name; a case removed since REDTEAM_BASE fails
	$(API) uv run python -m studio.agent.redteam run --base $(REDTEAM_BASE)

gen-api:
	$(WEB) pnpm gen:api

seed: migrate
	$(API) uv run python -m studio.seed
