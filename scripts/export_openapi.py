"""Write the API's OpenAPI document to docs/openapi.json.

The file is a committed snapshot: a test compares it with what the running code
produces, so a change to the API is always a deliberate, reviewable change. The web
client generates its TypeScript types from this document and checks it is not stale.

Usage:
    uv run python scripts/export_openapi.py          # rewrite the snapshot
    uv run python scripts/export_openapi.py --check  # exit 1 if it is out of date
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# The document does not depend on real settings, but importing the app reads them.
for name, value in {
    "SMMS_SECRET_KEY": "snapshot-only-secret-key-0123456789abcdef",
    "SMMS_DB_USER": "x",
    "SMMS_DB_PASSWORD": "x",
    "SMMS_DB_NAME": "x",
    "SMMS_S3_ACCESS_KEY": "x",
    "SMMS_S3_SECRET_KEY": "x",
}.items():
    os.environ.setdefault(name, value)

from backend.app.main import app  # noqa: E402

SNAPSHOT = ROOT / "docs" / "openapi.json"


def render() -> str:
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the snapshot is stale")
    args = parser.parse_args()
    current = render()
    if args.check:
        if not SNAPSHOT.exists() or SNAPSHOT.read_text(encoding="utf-8") != current:
            print(
                "docs/openapi.json is out of date: run scripts/export_openapi.py", file=sys.stderr
            )
            return 1
        print("docs/openapi.json is up to date")
        return 0
    SNAPSHOT.write_text(current, encoding="utf-8", newline="\n")
    print(f"wrote {SNAPSHOT.relative_to(ROOT)} ({len(app.openapi()['paths'])} paths)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
