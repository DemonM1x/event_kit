#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 4 ]]; then
  printf '%s\n' 'Usage: bash p15/acceptance.sh PYTHON_HTTP_PORT RUST_HTTP_PORT SWITCH_HTTP_PORT FRONTEND_PORT' >&2
  exit 2
fi

printf '%s\n' 'Checking Docker Engine and Compose'
docker info --format '{{.ServerVersion}}'
docker compose version

python_port=$1
rust_port=$2
switch_port=$3
frontend_port=$4
for port in "$python_port" "$rust_port" "$switch_port" "$frontend_port"; do
  if [[ ! "$port" =~ ^[1-9][0-9]{3,4}$ ]] || (( port < 1024 || port > 65535 )); then
    printf '%s\n' 'Use four distinct unprivileged ports in the range 1024–65535.' >&2
    exit 2
  fi
done
if [[ $(printf '%s\n' "$python_port" "$rust_port" "$switch_port" "$frontend_port" | sort -un | wc -l) != 4 ]]; then
  printf '%s\n' 'Use four distinct ports.' >&2
  exit 2
fi

umask 077
results=$(mktemp -d "$PWD/.env.p15.XXXXXX")
echo "P15 logs: $results"
project="eventkit-p15-$(basename "$results" | cut -d. -f4 | tr '[:upper:]' '[:lower:]')"
stand=backend-rust/tests

original_env=$(bash "$stand/prepare-stand.sh" "$python_port")
python_env=$(bash "$stand/prepare-stand.sh" "$python_port")
rust_env=$(bash "$stand/prepare-stand.sh" "$rust_port" "$python_env")
switch_env=$(bash "$stand/prepare-stand.sh" "$switch_port")
sed -i \
  -e "s|^FRONTEND_PORT=.*|FRONTEND_PORT=$frontend_port|" \
  -e "s|^PUBLIC_ORIGIN=.*|PUBLIC_ORIGIN=http://localhost:$frontend_port|" \
  -e "s|^ALLOWED_ORIGINS=.*|ALLOWED_ORIGINS=[\"http://localhost:$frontend_port\"]|" \
  "$switch_env"

failed=0
run_check() {
  local name=$1
  shift
  echo "Running $name"
  if "$@" 2>&1 | tee "$results/$name.log" &&
    ! grep -Eq '^=+ [^=]*[1-9][0-9]* (skipped|xfailed|xpassed)(,| |$)' "$results/$name.log"; then
    echo "$name passed"
  else
    printf '%s\n' "$name failed or contained skipped tests" >&2
    failed=1
  fi
}

git rev-parse HEAD | tee "$results/revision.txt"
run_check contract python3 p15/check-contract.py
run_check typescript npm --prefix frontend run generate:api -- --check
run_check fmt bash -c 'cd backend-rust && cargo fmt --all -- --check'
run_check clippy bash -c 'cd backend-rust && cargo clippy --locked --workspace --all-targets --all-features -- -D warnings'
run_check rust-unit bash -c 'cd backend-rust && cargo test --locked --workspace'
run_check rust-release bash -c 'cd backend-rust && cargo build --locked --release'
run_check python-original bash "$stand/python-reference.sh" "$original_env" "$project-reference"
run_check python-http bash "$stand/http-stand.sh" "$python_env" "$project-python" python
run_check rust-http env EVENTKIT_RUN_POSTGRES_TESTS=1 bash "$stand/http-stand.sh" "$rust_env" "$project-rust" rust
run_check separate-database-interop bash "$stand/auth-interop-stand.sh" \
  "$python_env" "$project-python" "$rust_env" "$project-rust"
run_check switch-and-browser bash p15/switch-stand.sh "$switch_env" "$project-switch" run "$results"
exit "$failed"