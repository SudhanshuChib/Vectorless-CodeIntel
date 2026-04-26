"""Run all stdlib-only smoke tests in sequence.

These are sanity checks runnable in any Python 3.10+ environment with
`pathspec` and `PyYAML` installed. They prove the algorithmic core of the
indexer works without needing pydantic/typer/rich/tree-sitter.

The full pytest suite under `tests/` exercises the same logic end-to-end
in an environment with all dependencies installed.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"

SCRIPTS_TO_RUN = [
    "smoke_python_parser.py",
    "smoke_relationship_extractor.py",
    "smoke_scanner.py",
    "smoke_summarizer.py",
    "smoke_phase2.py",
    "smoke_phase3.py",
    "smoke_phase5.py",
    "smoke_phase6.py",
]


def main() -> int:
    failures = 0
    for name in SCRIPTS_TO_RUN:
        path = SCRIPTS / name
        print(f"\n{'=' * 70}\n  {name}\n{'=' * 70}")
        result = subprocess.run(
            [sys.executable, str(path)],
            cwd=str(REPO),
            capture_output=False,
        )
        if result.returncode != 0:
            failures += 1
            print(f"!! {name} FAILED with exit code {result.returncode}")

    print(f"\n{'=' * 70}")
    if failures == 0:
        print(f"ALL {len(SCRIPTS_TO_RUN)} smoke tests passed.")
        return 0
    print(f"{failures}/{len(SCRIPTS_TO_RUN)} smoke tests FAILED.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
