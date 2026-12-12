import argparse
import json
from pathlib import Path

from app.main import create_contract_app

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = ROOT / "contracts" / "openapi.json"


def snapshot() -> str:
    return (
        json.dumps(create_contract_app().openapi(), ensure_ascii=False, sort_keys=True, indent=2)
        + "\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export EventKit OpenAPI without runtime configuration"
    )
    parser.add_argument(
        "--check", action="store_true", help="fail if the committed snapshot differs"
    )
    args = parser.parse_args()
    content = snapshot()
    if args.check:
        if not SNAPSHOT.exists() or SNAPSHOT.read_text(encoding="utf-8") != content:
            raise SystemExit("OpenAPI snapshot differs. Run python -m app.scripts.export_openapi")
    else:
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(content, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
