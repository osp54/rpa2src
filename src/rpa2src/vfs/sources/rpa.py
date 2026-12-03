"""Entries of one RPA archive."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from rpa2src.errors import FormatError
from rpa2src.formats import rpa
from rpa2src.vfs.entry import ArchiveMember, Entry, normalize_logical


def open_index(path: Path) -> tuple[rpa.RpaIndex, Path]:
    """Read the index of an archive. Returns (index, path of the file holding the data)."""
    if path.suffix.lower() == ".rpi":
        data_path = path.with_suffix(".rpa")
        size = data_path.stat().st_size if data_path.exists() else None
        return rpa.read_rpi(path.read_bytes(), size), data_path
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(rpa.HEADER_PEEK)
        if rpa.detect(head) is None:
            raise FormatError(
                f"{path.name}: unknown archive header {head[:12]!r}",
                code="ARC010",
                hint="the game may use a custom archive format; try --try-harder or --inject",
            )
        return rpa.read_index(f, size), path


class RpaSource:
    def __init__(self, path: Path, label: str) -> None:
        self.path = path
        self.id = f"rpa:{label}"
        self.index, self.data_path = open_index(path)

    @property
    def version(self) -> str:
        return self.index.version

    def entries(self) -> Iterator[Entry]:
        for name in sorted(self.index.entries):
            yield Entry(
                logical=normalize_logical(name),
                raw_name=name,
                size=self.index.size_of(name),
                origin=ArchiveMember(self.data_path, self.index.entries[name]),
                source_id=self.id,
            )
