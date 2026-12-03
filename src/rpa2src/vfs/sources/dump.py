"""A dump made by injection mode (DESIGN §5.10): what the running game handed over.

Layout: ``scripts/<name>.rpyc`` (standard RPC2 containers), ``files/<name>``, and the
payload's ``manifest.json``. Everything in it came from the game and is treated as
untrusted like any other source: same safe unpickler, same path checks, same limits.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from rpa2src.vfs.entry import Entry, LooseFile, normalize_logical
from rpa2src.vfs.sources.dir import walk_loose

DUMP_ID = "dump"
SCHEMA = "rpa2src.dump/1"


def is_dump(path: Path) -> bool:
    return (path / "DONE").is_file() and (path / "manifest.json").is_file()


def dump_input(path: Path) -> str | None:
    """The game folder the dump was taken from, as recorded by rpa2src."""
    try:
        meta: Any = json.loads((path / ".rpa2src" / "manifest.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or meta.get("schema") != SCHEMA:
        return None
    value = meta.get("input", {}).get("path")
    return value if isinstance(value, str) else None


class DumpSource:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.id = DUMP_ID

    def entries(self) -> Iterator[Entry]:
        for sub in ("scripts", "files"):
            base = self.path / sub
            if not base.is_dir():
                continue
            for rel, path in walk_loose(base):
                yield Entry(
                    logical=normalize_logical(rel),
                    raw_name=f"{sub}/{rel}",
                    size=path.stat().st_size,
                    origin=LooseFile(path),
                    source_id=self.id,
                )
