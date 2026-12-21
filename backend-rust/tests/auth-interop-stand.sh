#!/usr/bin/env bash
set -euo pipefail

python_env=${1:?Pass the Python test env}
python_project=${2:?Pass the Python test project name}
rust_env=${3:?Pass the Rust test env with the same auth secrets}
rust_project=${4:?Pass the Rust test project name}
[[ "$python_project" != "$rust_project" ]]
source "$(dirname "${BASH_SOURCE[0]}")/test-compose.sh"

test_compose_args "$python_env" "$python_project"
python_compose=("${dc[@]}" -f backend-rust/tests/compose.http.yaml)
test_compose_args "$rust_env" "$rust_project"
rust_compose=("${dc[@]}" -f compose.rust.yaml -f backend-rust/tests/compose.http.yaml)
trap '"${python_compose[@]}" down; "${rust_compose[@]}" down' EXIT
"${python_compose[@]}" up -d --wait backend
"${rust_compose[@]}" up -d --wait backend

test_dsn() {
  local dsn
  dsn=$(sed -n 's/^MIGRATION_DATABASE_URL=//p' "$1")
  printf '%s' "${dsn/@db:5432/@$2}"
}
export EVENTKIT_PYTHON_URL="http://127.0.0.1:$(sed -n 's/^BACKEND_PORT=//p' "$python_env")"
export EVENTKIT_RUST_URL="http://127.0.0.1:$(sed -n 's/^BACKEND_PORT=//p' "$rust_env")"
export EVENTKIT_PYTHON_DATABASE_URL
EVENTKIT_PYTHON_DATABASE_URL=$(test_dsn "$python_env" "$("${python_compose[@]}" port db 5432)")
export EVENTKIT_RUST_DATABASE_URL
EVENTKIT_RUST_DATABASE_URL=$(test_dsn "$rust_env" "$("${rust_compose[@]}" port db 5432)")
docker run --rm --network host \
  -v "$PWD/backend-rust/tests/http:/http-tests:ro" \
  -v "$PWD/contracts:/contracts:ro" \
  -e EVENTKIT_PYTHON_URL -e EVENTKIT_RUST_URL \
  -e EVENTKIT_CONTRACTS=/contracts \
  -e EVENTKIT_PYTHON_DATABASE_URL -e EVENTKIT_RUST_DATABASE_URL eventkit-backend:test \
  python -m pytest -p no:cacheprovider /http-tests/auth_interop.py /http-tests/recommendations_interop.py
