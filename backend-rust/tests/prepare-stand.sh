#!/usr/bin/env bash
set -euo pipefail

# Run from the repository root. Each invocation creates a new stand directory.
stand=$(mktemp -d "$PWD/.env.rust-stand.XXXXXX")
chmod 700 "$stand"
for role in jwt csrf rate_limit; do
  if [[ -n ${2:-} ]]; then
    key="${role^^}_SECRET_FILE"
    cp -- "$(sed -n "s/^${key}=//p" "$2")" "$stand/$role"
  else
    openssl rand -base64 32 | tr '+/' '-_' > "$stand/$role"
  fi
  chmod 644 "$stand/$role"
done
bootstrap=$(openssl rand -hex 32)
migrate=$(openssl rand -hex 32)
runtime=$(openssl rand -hex 32)
sed -E '/^(POSTGRES_DB|POSTGRES_PASSWORD|EVENTKIT_MIGRATION_PASSWORD|EVENTKIT_RUNTIME_PASSWORD|DATABASE_URL|MIGRATION_DATABASE_URL|JWT_SECRET_FILE|CSRF_SECRET_FILE|RATE_LIMIT_SECRET_FILE|BACKEND_PORT)=/d' .env.example > "$stand/env"
cat >> "$stand/env" <<EOF
POSTGRES_DB=eventkit_test
POSTGRES_PASSWORD=$bootstrap
EVENTKIT_MIGRATION_PASSWORD=$migrate
EVENTKIT_RUNTIME_PASSWORD=$runtime
DATABASE_URL=postgresql+asyncpg://eventkit_runtime:$runtime@db:5432/eventkit_test
MIGRATION_DATABASE_URL=postgresql+asyncpg://eventkit_migrator:$migrate@db:5432/eventkit_test
JWT_SECRET_FILE=$stand/jwt
CSRF_SECRET_FILE=$stand/csrf
RATE_LIMIT_SECRET_FILE=$stand/rate_limit
BACKEND_PORT=${1:?Pass a free loopback port}
EOF
printf '%s\n' "$stand/env"
