#!/usr/bin/env bash
set -euo pipefail

env_file=${1:?Pass the isolated env file}
project=${2:?Pass the isolated Compose project}
action=${3:?Pass run or a switch action}
[[ "$project" =~ ^eventkit-p15-[a-z0-9]+-switch$ ]]
source backend-rust/tests/test-compose.sh
test_compose_args "$env_file" "$project"
rust=("${dc[@]}" -f compose.rust.yaml -f backend-rust/tests/compose.http.yaml)
dc+=(-f backend-rust/tests/compose.http.yaml)

sql() {
  "${dc[@]}" exec -T db sh -ec 'exec psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}

start_rust() {
  "${rust[@]}" up -d --no-deps --force-recreate --wait --wait-timeout 120 backend
}

case "$action" in
  rust)
    "${dc[@]}" stop backend
    start_rust
    "${rust[@]}" exec -T backend eventkit-backend --check-ready
    "${rust[@]}" exec -T backend eventkit-backend --cleanup-auth-sessions
    "${rust[@]}" exec -T backend eventkit-backend --cleanup-rate-limits
    ;;
  python)
    "${rust[@]}" stop backend
    container=$("${rust[@]}" ps -aq backend)
    [[ $(docker inspect --format '{{.State.ExitCode}}' "$container") == 0 ]]
    "${dc[@]}" up -d --no-deps --force-recreate --wait --wait-timeout 120 backend
    "${dc[@]}" exec -T backend python -m app.scripts.check_ready
    "${dc[@]}" exec -T backend python -m app.scripts.cleanup_auth_sessions
    "${dc[@]}" exec -T backend python -m app.scripts.cleanup_rate_limits
    ;;
  restore)
    "${dc[@]}" exec -T db sh -ec 'exec createdb -U "$POSTGRES_USER" -T template0 eventkit_p15_restore'
    sql <<'SQL'
REVOKE ALL ON DATABASE eventkit_p15_restore FROM PUBLIC;
GRANT CONNECT ON DATABASE eventkit_p15_restore TO eventkit_runtime;
SQL
    "${dc[@]}" exec -T db sh -ec 'exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' |
      "${dc[@]}" exec -T db sh -ec 'exec pg_restore --exit-on-error -U "$POSTGRES_USER" -d eventkit_p15_restore'
    ;;
  logs)
    "${dc[@]}" logs --no-color backend
    ;;
  run)
    results=${4:?Pass the results directory}
    [[ -d "$results" ]]
    if docker volume inspect "${project}_postgres_data_alpine" >/dev/null 2>&1; then
      printf '%s\n' 'Use a fresh P15 Compose project for the switch.' >&2
      exit 2
    fi
    trap '"${dc[@]}" down' EXIT
    "${dc[@]}" config --quiet
    "${rust[@]}" config --quiet
    "${dc[@]}" build backend migrate frontend
    "${rust[@]}" build backend
    "${dc[@]}" up -d --wait --wait-timeout 120 db migrate backend frontend
    "${dc[@]}" run --rm --no-deps migrate alembic check
    "${dc[@]}" run --rm --no-deps migrate python -m app.scripts.seed_reference

    export EVENTKIT_P15_ENV_FILE="$env_file" EVENTKIT_P15_PROJECT="$project"
    export EVENTKIT_PUBLIC_ORIGIN
    EVENTKIT_PUBLIC_ORIGIN=$(sed -n 's/^PUBLIC_ORIGIN=//p' "$env_file")
    export EVENTKIT_BASE_URL="$EVENTKIT_PUBLIC_ORIGIN"
    db_endpoint=$("${dc[@]}" port db 5432)
    migrator_dsn=$(sed -n 's/^MIGRATION_DATABASE_URL=//p' "$env_file")
    runtime_dsn=$(sed -n 's/^DATABASE_URL=//p' "$env_file")
    export EVENTKIT_P2_DATABASE_URL="${migrator_dsn/@db:5432/@$db_endpoint}"
    export EVENTKIT_TEST_DATABASE_URL="${runtime_dsn/@db:5432/@$db_endpoint}"
    export EVENTKIT_CONTRACTS="$PWD/contracts"
    export PYTHONPATH="$PWD/backend-rust/tests/http"
    switch_failed=0
    uv run --locked --project backend python -m pytest -p no:cacheprovider p15/test_switch.py || switch_failed=1

    start_rust
    export PLAYWRIGHT_BASE_URL="$EVENTKIT_PUBLIC_ORIGIN"
    browser_failed=0
    for spec in frontend/tests/e2e/*.spec.ts; do
      # Fixture isolation for files registering multiple accounts at the same loopback IP.
      sql <<< 'DELETE FROM rate_limit_buckets'
      report="$results/$(basename "$spec" .spec.ts).playwright.json"
      if ! PLAYWRIGHT_JSON_OUTPUT_FILE="$report" npm --prefix frontend run test:e2e -- \
        "$(basename "$spec")" --workers=1 --forbid-only --reporter=list,json ||
        ! node -e 'const { expected, skipped } = JSON.parse(require("fs").readFileSync(process.argv[1])).stats; process.exit(expected > 0 && skipped === 0 ? 0 : 1)' "$report"; then
        browser_failed=1
      fi
    done
    (( switch_failed == 0 && browser_failed == 0 ))
    ;;
  *)
    printf '%s\n' 'Unknown P15 switch action.' >&2
    exit 2
    ;;
esac