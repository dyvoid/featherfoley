"""Write the module registry as JSON for the web e2e mock (web/e2e/fxModules.json).

    uv run python -m featherfoley.fx.snapshot web/e2e/fxModules.json

tests/test_fx.py fails when the committed snapshot no longer matches the registry.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .modules import describe_registry


def snapshot_text() -> str:
    # Key order is kept: the parameter order is the order controls appear in.
    return json.dumps(describe_registry(), indent=2) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    Path(argv[0]).write_text(snapshot_text(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
