"""Write the OpenAPI document the server generates to protocol/openapi.json, or check it's current.

uv run tools/spec.py          # write it
uv run tools/spec.py --check  # fail if the committed file differs
"""

import sys
from pathlib import Path

from ito.http.app import spec_json

target = Path(__file__).parents[1] / "protocol" / "openapi.json"


def main() -> int:
    text = spec_json()
    if "--check" in sys.argv:
        if not target.exists() or target.read_text() != text:
            print("protocol/openapi.json is stale: run uv run tools/spec.py and commit it.")
            return 1
        return 0
    target.parent.mkdir(exist_ok=True)
    target.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
