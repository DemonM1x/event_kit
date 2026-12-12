#!/bin/sh
# Run from any directory after copying the F0 package to EventKit.
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
[ -f "$ROOT/contracts/openapi.json" ] || { echo 'Missing contracts/openapi.json' >&2; exit 1; }
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e npm_config_cache=/tmp/npm-cache \
  --mount "type=bind,source=$ROOT/frontend,target=/app/frontend" \
  --mount "type=bind,source=$ROOT/contracts,target=/app/contracts,readonly" \
  --workdir /tmp node:24.11.1-bookworm-slim sh -ec '
    work=$(mktemp -d)
    cd "$work"
    cp /app/frontend/package.json /app/frontend/.npmrc .
    if [ -f /app/frontend/package-lock.json ]; then
      cp /app/frontend/package-lock.json .
    else
      npm install --package-lock-only --no-audit --no-fund
    fi
    npm ci --no-audit --no-fund
    ./node_modules/.bin/openapi-typescript /app/contracts/openapi.json -o /app/frontend/src/api/generated/schema.ts
    cp package-lock.json /app/frontend/package-lock.json
    cd /app/frontend
    "$work/node_modules/.bin/prettier" --write .
  '
printf '%s\n' 'Bootstrap complete. Commit package-lock.json and src/api/generated/schema.ts.'
