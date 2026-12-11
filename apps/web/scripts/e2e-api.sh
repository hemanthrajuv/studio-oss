#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# The API and a worker as the Playwright flows expect them (docs/technical.md, "Tests"):
#   STUDIO_ENV=test           the test database (STUDIO_TEST_DATABASE_URL) and the fake language model
#   STUDIO_AUTOCHECK_DEFAULT=on  automatic checks on, as in production (with STUDIO_ENV=test they default to off)
# Usage, from anywhere:  apps/web/scripts/e2e-api.sh   (then, in another terminal: cd apps/web && pnpm test:e2e)
#   E2E_API_PORT  the API's port (default 8000; the web app reaches it through STUDIO_API_URL)
# Stops the API and the worker when it exits (Ctrl-C).
set -euo pipefail
cd "$(dirname "$0")/../../api"
export STUDIO_ENV=test STUDIO_AUTOCHECK_DEFAULT=on
uv run alembic upgrade head
pids=()
trap 'kill "${pids[@]}" 2>/dev/null || true; wait' EXIT INT TERM
uv run uvicorn studio.main:app --host 127.0.0.1 --port "${E2E_API_PORT:-8000}" & pids+=($!)
uv run python -m studio.worker --pools llm,gen,render & pids+=($!)
wait -n
