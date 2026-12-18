"""Check that nothing on the never-publish list would be committed.

It applies the project's .gitignore with the same rules git uses (via `pathspec`) and then:

1. checks that .gitignore covers every never-publish pattern, using sample paths;
2. lists every file that would be published, and fails if any of them is on the
   never-publish list.

Usage:
    uv run python scripts/check_publishable.py              # check, exit 1 on problems
    uv run python scripts/check_publishable.py --list       # also print publishable files
    uv run python scripts/check_publishable.py --copy-to D  # copy publishable files to D
"""

from __future__ import annotations

import argparse
import fnmatch
import shutil
import sys
from pathlib import Path

import pathspec

ROOT = Path(__file__).resolve().parent.parent

# Never publish these. Patterns are matched against POSIX paths relative to ROOT.
NEVER_PUBLISH = [
    ".env",
    ".env.*",  # any env file except .env.example (allowed below)
    "*.pyc",
    "*/__pycache__/*",
    "__pycache__/*",
    ".coverage",
    ".coverage.*",
    "htmlcov/*",
    ".pytest_cache/*",
    "var/*",
    "frontend/node_modules/*",
    "frontend/dist/*",
    "frontend/playwright-report/*",
    "frontend/test-results/*",
    "frontend/lighthouse-report.json",
]
ALLOWED = {".env.example"}

# One sample path per pattern: .gitignore must ignore each of these.
SAMPLES = [
    ".env",
    ".env.local",
    "app.pyc",
    "utils/__pycache__/x.cpython-314.pyc",
    ".coverage",
    "htmlcov/index.html",
    ".pytest_cache/README.md",
    "var/uploads/0123456789abcdef0123456789abcdef.jpg",
    "frontend/node_modules/react/index.js",
    "frontend/dist/index.html",
    "frontend/playwright-report/index.html",
    "frontend/test-results/x/trace.zip",
    "frontend/lighthouse-report.json",
]

# Never walked: the repository itself and the local virtualenv.
SKIP_DIRS = {".git", ".venv"}


def load_spec() -> pathspec.GitIgnoreSpec:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    return pathspec.GitIgnoreSpec.from_lines(lines)


def publishable_files(spec: pathspec.GitIgnoreSpec) -> list[str]:
    """Every file git would pick up with `git add -A`, as POSIX relative paths."""
    found: list[str] = []

    def walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir()):
            rel = entry.relative_to(ROOT).as_posix()
            if entry.is_dir():
                if entry.name in SKIP_DIRS or spec.match_file(rel + "/"):
                    continue
                walk(entry)
            elif not spec.match_file(rel):
                found.append(rel)

    walk(ROOT)
    return found


def is_never_publish(rel: str) -> bool:
    if rel in ALLOWED:
        return False
    return any(fnmatch.fnmatchcase(rel, pattern) for pattern in NEVER_PUBLISH)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true", help="print publishable files")
    parser.add_argument("--copy-to", type=Path, help="copy publishable files to this folder")
    args = parser.parse_args()

    spec = load_spec()
    problems: list[str] = []

    for sample in SAMPLES:
        if not spec.match_file(sample):
            problems.append(f".gitignore does not cover never-publish path: {sample}")
    if spec.match_file(".env.example"):
        problems.append(".gitignore hides .env.example, which must be published")

    files = publishable_files(spec)
    for rel in files:
        if is_never_publish(rel):
            problems.append(f"would be published but must not be: {rel}")

    if args.list:
        print("\n".join(files))

    if args.copy_to:
        dest = args.copy_to.resolve()
        if dest.exists() and any(dest.iterdir()):
            print(f"refusing to copy: {dest} is not empty", file=sys.stderr)
            return 2
        for rel in files:
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, target)
        print(f"copied {len(files)} files to {dest}")

    if problems:
        print("FAIL", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"OK: {len(files)} publishable files, none on the never-publish list")
    return 0


if __name__ == "__main__":
    sys.exit(main())
