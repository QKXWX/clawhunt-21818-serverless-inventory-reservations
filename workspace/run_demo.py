"""Run the bundled synthetic inventory batches against the local handler."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from inventory import handler

EXAMPLES = Path(__file__).parent / "examples"


def load(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def main() -> None:
    if "--mixed" in sys.argv[1:]:
        names = ["events_mixed.json"]
    else:
        names = ["events_batch.json", "events_retry.json"]
    for name in names:
        print(f"== {name} ==")
        print(json.dumps(handler(load(name)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
