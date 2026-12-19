#!/usr/bin/env bash

test_compose_args() {
  local env_file=$1 project=$2
  local database migration runtime name
  local -a unset_options=()
  database=$(sed -n 's/^POSTGRES_DB=//p' "$env_file")
  migration=$(sed -n 's/^MIGRATION_DATABASE_URL=//p' "$env_file")
  runtime=$(sed -n 's/^DATABASE_URL=//p' "$env_file")
  if [[ ! "$database" =~ ^[a-z0-9_]+_test$ ||
        ! "$migration" =~ ^postgresql\+asyncpg://eventkit_migrator:[^@/?#[:space:]]+@db:5432/"$database"$ ||
        ! "$runtime" =~ ^postgresql\+asyncpg://eventkit_runtime:[^@/?#[:space:]]+@db:5432/"$database"$ ]]; then
    printf 'Use an isolated PostgreSQL env file from prepare-stand.sh\n' >&2
    return 2
  fi
  # Compose resolves inherited environment before --env-file. Force the stand's values.
  while IFS= read -r name; do
    unset_options+=(-u "$name")
  done < <(sed -nE 's/^([A-Z_][A-Z_0-9]*)=.*/\1/p' "$env_file")
  dc=(env "${unset_options[@]}" docker compose --env-file "$env_file" -p "$project" -f compose.yaml)
}
