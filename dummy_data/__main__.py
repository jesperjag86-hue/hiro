"""uv run python -m dummy_data [--json-only] [folder]   (default folder: .data)"""

import sys
from pathlib import Path

from dummy_data import make_all

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--json-only"]
    folder = Path(args[0]) if args else Path(".data")
    for path in make_all(folder, json_only="--json-only" in sys.argv[1:]):
        print(path)
