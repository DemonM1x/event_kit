import hashlib
import json
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[2]
manifest = json.loads((root / "backend-rust/tests/reference.json").read_text(encoding="utf-8"))
snapshot = (root / "contracts/openapi.json").read_text(encoding="utf-8").encode()
if hashlib.sha256(snapshot).hexdigest() != manifest["openapi_sha256"]:
    raise SystemExit("OpenAPI changed from the pinned Python reference")
operations = {
    operation["operationId"]
    for path in json.loads(snapshot)["paths"].values()
    for operation in path.values()
}
if len(operations) != 52 or not set(manifest["implemented_operations"]) <= operations:
    raise SystemExit("Expected 52 EventKit operations in the pinned snapshot")
for path, identifier in [
    ("contracts/examples", "examples_git_tree"),
    ("contracts/openapi.json", "openapi_git_blob"),
]:
    reference = subprocess.check_output(
        ["git", "rev-parse", f"{manifest['python_revision']}:{path}"], cwd=root, text=True
    ).strip()
    if reference != manifest[identifier]:
        raise SystemExit(f"Unexpected reference object for {path}")
    result = subprocess.run(
        ["git", "-c", "core.filemode=false", "diff", "--quiet", "--ignore-cr-at-eol",
         manifest["python_revision"], "--", path],
        cwd=root,
        check=False,
    )
    if result.returncode:
        raise SystemExit(f"{path} differs from the pinned Python reference or the revision is missing")
