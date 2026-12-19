#!/usr/bin/env bash
set -euo pipefail

env_file=${1:?Pass isolated env file}
project=${2:?Pass isolated project name}
implementation=${3:?Pass python or rust}
source "$(dirname "${BASH_SOURCE[0]}")/test-compose.sh"
test_compose_args "$env_file" "$project"
case "$implementation" in
  rust) dc+=(-f compose.rust.yaml) ;;
  python) ;;
  *) exit 2 ;;
esac
dc+=(-f backend-rust/tests/compose.http.yaml)
trap '"${dc[@]}" down' EXIT
"${dc[@]}" config --quiet
"${dc[@]}" build backend migrate
"${dc[@]}" up -d --wait db
"${dc[@]}" up -d --no-deps backend

port=$(sed -n 's/^BACKEND_PORT=//p' "$env_file")
url="http://127.0.0.1:$port"
until_live() {
  for _ in {1..30}; do
    if curl --fail --silent --max-time 2 --output /dev/null "$url/health/live"; then
      return
    fi
    sleep 1
  done
  "${dc[@]}" logs backend
  return 1
}
http_tests() {
  local readiness=$1
  shift
  docker run --rm --network host \
    -v "$PWD/backend-rust/tests/http:/http-tests:ro" \
    -v "$PWD/contracts:/contracts:ro" \
    -e "EVENTKIT_BASE_URL=$url" -e EVENTKIT_CONTRACTS=/contracts \
    -e "EVENTKIT_EXPECT_READY=$readiness" eventkit-backend:test \
    python -m pytest -p no:cacheprovider /http-tests/contract_http.py "$@"
}
sql() {
  "${dc[@]}" exec -T db sh -c 'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}

until_live
http_tests 0 -k test_health
"${dc[@]}" run --rm --no-deps migrate alembic upgrade 0011_inquiries
sql <<'SQL'
INSERT INTO users (id, name, email, password_hash, role)
VALUES ('b533b5d9-78d8-458b-be2f-ef257ed19dc4', 'Fixture', 'fixture@example.com', 'disabled-fixture', 'customer')
ON CONFLICT (id) DO NOTHING;
SQL
http_tests 0 -k test_health
"${dc[@]}" up -d --no-deps --force-recreate migrate
"${dc[@]}" wait migrate
http_tests 1
[[ $(sql <<< "SELECT count(*) FROM users WHERE email = 'fixture@example.com'") == 1 ]]
[[ $(sql <<< "SELECT count(*) FROM users") == 1 ]]
[[ $(sql <<< "SELECT count(*) FROM events") == 0 ]]

db_endpoint=$("${dc[@]}" port db 5432)
migration_dsn=$(sed -n 's/^MIGRATION_DATABASE_URL=//p' "$env_file")
export EVENTKIT_P2_DATABASE_URL="${migration_dsn/@db:5432/@$db_endpoint}"
runtime_dsn=$(sed -n 's/^DATABASE_URL=//p' "$env_file")
export EVENTKIT_TEST_DATABASE_URL="${runtime_dsn/@db:5432/@$db_endpoint}"
for _ in 1 2; do
  "${dc[@]}" run --rm --no-deps \
    -v "$PWD/config/requirement_rules.v1.json:/p3-rules.json:ro" \
    -e REQUIREMENT_RULES_PATH=/p3-rules.json migrate python -m app.scripts.seed_reference
done
docker run --rm --network host \
  -v "$PWD/backend-rust/tests/http:/http-tests:ro" \
  -v "$PWD/contracts:/contracts:ro" \
  -e "EVENTKIT_BASE_URL=$url" -e EVENTKIT_P2_DATABASE_URL -e EVENTKIT_TEST_DATABASE_URL \
  -e EVENTKIT_CONTRACTS=/contracts \
  eventkit-backend:test python -m pytest -p no:cacheprovider \
  /http-tests/auth_http.py /http-tests/seller_http.py /http-tests/availability_http.py /http-tests/catalog_http.py \
  /http-tests/events_http.py

if [[ "$implementation" == rust ]]; then
  "${dc[@]}" exec -T backend eventkit-backend --cleanup-auth-sessions
  [[ $(sql <<< "SELECT count(*) FROM auth_sessions WHERE family_expires_at <= now()") == 0 ]]
  "${dc[@]}" exec -T backend eventkit-backend --check-ready
  docker run --rm --network none eventkit-backend-rust:local --export-openapi | cmp - contracts/openapi.json
  if [[ ${EVENTKIT_RUN_POSTGRES_TESTS:-0} == 1 ]]; then
    (cd backend-rust && cargo test --locked --features postgres-tests --test postgres)
  fi
fi

"${dc[@]}" stop db
http_tests 0 -k test_health
"${dc[@]}" up -d --wait db
http_tests 1 -k test_health
