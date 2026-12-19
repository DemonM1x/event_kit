"""Prepare isolated Docker Compose settings and synthetic benchmark credentials."""

import argparse
import os
import re
import secrets
from pathlib import Path

from benchmarks.dataset import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset", required=True, help="Unique benchmark volume suffix"
    )
    parser.add_argument("--port", type=int, required=True, help="Loopback backend port")
    args = parser.parse_args()
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,23}", args.dataset)
        or not 1 <= args.port <= 65535
    ):
        parser.error(
            "Use a lowercase dataset suffix of 1–24 characters and a valid port"
        )

    env_file = ROOT / f".env.bench-{args.dataset}"
    private = Path("benchmarks/.results") / f"stand-{args.dataset}"
    if env_file.exists() or (ROOT / private).exists():
        parser.error("Use a fresh benchmark dataset suffix")

    bootstrap, migration, runtime = (secrets.token_urlsafe(36) for _ in range(3))
    values = {
        "POSTGRES_PASSWORD": bootstrap,
        "EVENTKIT_MIGRATION_PASSWORD": migration,
        "EVENTKIT_RUNTIME_PASSWORD": runtime,
        "DATABASE_URL": f"postgresql+asyncpg://eventkit_runtime:{runtime}@db:5432/eventkit",
        "MIGRATION_DATABASE_URL": f"postgresql+asyncpg://eventkit_migrator:{migration}@db:5432/eventkit",
    }
    for key in ("jwt", "csrf", "rate_limit"):
        relative = private / "secrets" / key
        values[f"{key.upper()}_SECRET_FILE"] = f"./{relative.as_posix()}"
    (ROOT / private).mkdir(mode=0o700, parents=True, exist_ok=False)
    (ROOT / private / "secrets").mkdir(mode=0o700)
    for key in ("jwt", "csrf", "rate_limit"):
        (ROOT / private / "secrets" / key).write_text(
            secrets.token_urlsafe(48), encoding="utf-8"
        )
    (ROOT / private / "password").write_text(
        f"Bench-93-{secrets.token_urlsafe(24)}", encoding="utf-8"
    )

    template = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    lines = []
    for line in template:
        key, _, _ = line.partition("=")
        lines.append(f"{key}={values[key]}" if key in values else line)
    lines.extend((f"BENCHMARK_DATASET={args.dataset}", f"BENCHMARK_PORT={args.port}"))
    descriptor = os.open(env_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")
    print(f"Prepared {env_file.name} and {private.as_posix()}/password")


if __name__ == "__main__":
    main()
