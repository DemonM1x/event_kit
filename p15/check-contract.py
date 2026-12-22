import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_CHECK = ROOT / "backend-rust/tests/check-reference.py"
MANIFEST = json.loads(REFERENCE_CHECK.with_name("reference.json").read_text(encoding="utf-8"))

REFERENCE_INPUTS = (
    "backend/app",
    "backend/migrations",
    "backend/Dockerfile",
    "backend/uv.lock",
    "backend/pyproject.toml",
    "config/backend.json",
    "config/recommendation.json",
    "config/requirement_rules.v1.json",
)


def reference_differences(root: Path, revision: str) -> set[str]:
    # Compare working bytes with revision contents independently of Git checkout settings.
    archive = subprocess.check_output(
        ["git", "archive", "--format=tar", revision, "--", *REFERENCE_INPUTS], cwd=root
    )
    working_paths = subprocess.check_output(
        [
            "git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
            "--", *REFERENCE_INPUTS,
        ],
        cwd=root,
    )
    remaining = set(working_paths.decode().split("\0")) - {""}
    differences = set()
    with tarfile.open(fileobj=io.BytesIO(archive)) as reference:
        for member in reference:
            if member.isdir():
                continue
            path = root / member.name
            expected = reference.extractfile(member) if member.isfile() else None
            if (
                member.name not in remaining
                or path.is_symlink()
                or not path.is_file()
                or expected is None
                or path.read_bytes().replace(b"\r\n", b"\n")
                != expected.read().replace(b"\r\n", b"\n")
            ):
                differences.add(member.name)
            remaining.discard(member.name)
    return differences | remaining


subprocess.run([sys.executable, str(REFERENCE_CHECK)], cwd=ROOT, check=True)
if changed := reference_differences(ROOT, MANIFEST["python_revision"]):
    raise SystemExit("Pinned Python inputs differ:\n" + "\n".join(sorted(changed)))

snapshot = json.loads((ROOT / "contracts/openapi.json").read_text(encoding="utf-8"))
operations = {
    (
        method.upper(),
        path,
        operation["operationId"],
        operation.get("x-eventkit-roles", "P"),
    )
    for path, methods in snapshot["paths"].items()
    for method, operation in methods.items()
}
if len(operations) != 52 or sorted(row[2] for row in operations) != sorted(
    MANIFEST["implemented_operations"]
):
    raise SystemExit("Expected 52 implemented EventKit operations in the pinned snapshot")

registry = (ROOT / "contracts/backend-api.md").read_text(encoding="utf-8")
rows = re.findall(
    r"^\| \x60([A-Z]+) (/[^\x60]+)\x60 \| \x60(\w+)\x60 \| [^|]+\| ([PACS]) ·",
    registry,
    re.M,
)
if len(rows) != len(operations) or set(rows) != operations:
    raise SystemExit("API registry differs from OpenAPI in method, path, operation ID or role")

print(f"Verified Python reference {MANIFEST['python_revision']} with 52 operations")
for path in (
    "backend-rust/Cargo.lock",
    "backend/tests/contracts/engine_p8.json",
    "backend/tests/contracts/engine_p8.expected.json",
    "backend/tests/contracts/engine_p9.json",
    "backend/tests/contracts/engine_p9.expected.json",
):
    normalized = (ROOT / path).read_text(encoding="utf-8").encode()
    print(f"{hashlib.sha256(normalized).hexdigest()}  {path}")
