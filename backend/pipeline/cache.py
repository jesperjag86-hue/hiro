"""Content-addressed result store: .cache/<node>/<key>/result.json."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def atomic_write_json(path: Path, data: Any) -> None:
    """Write to a temp file in the same folder, then rename.

    Rename is atomic on POSIX, so parallel branches writing the same key never
    leave a half-written file behind; the last writer wins with identical data.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Cache:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def path(self, node: str, key: str) -> Path:
        return self.root / node / key / "result.json"

    def get(self, node: str, key: str) -> dict[str, Any] | None:
        p = self.path(node, key)
        try:
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return None
        except json.JSONDecodeError:
            # A corrupt entry is treated as a miss and overwritten.
            return None

    def put(self, node: str, key: str, record: dict[str, Any]) -> Path:
        p = self.path(node, key)
        atomic_write_json(p, record)
        return p


class NoCache:
    """Same interface as Cache, but never stores or finds anything."""

    def path(self, node: str, key: str) -> None:
        return None

    def get(self, node: str, key: str) -> None:
        return None

    def put(self, node: str, key: str, record: dict[str, Any]) -> None:
        return None
