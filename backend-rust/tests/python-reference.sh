#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/test-compose.sh"
test_compose_args "${1:?Pass isolated env file}" "${2:?Pass isolated project name}"
dc+=(-f compose.test.yaml)
trap '"${dc[@]}" down' EXIT
"${dc[@]}" config --quiet
"${dc[@]}" build migrate backend
"${dc[@]}" up -d --wait db
"${dc[@]}" run --rm --no-deps migrate alembic upgrade head
"${dc[@]}" run --rm --no-deps migrate alembic check
"${dc[@]}" run --rm --no-deps backend python -m app.scripts.export_openapi --check
"${dc[@]}" run --rm --no-deps backend python -m app.scripts.export_contract_fixtures --check
"${dc[@]}" run --rm --no-deps backend python -m pytest
