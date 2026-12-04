"""Entries of one RPA archive."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from rpa2src.errors import FormatError
from rpa2src.formats import rpa
from rpa2src.vfs.entry import ArchiveMember, Entry, normalize_logical


def open_index(path: Path, try_harder: bool = False) -> tuple[rpa.RpaIndex, Path]:
    """Read the index of an archive. Returns (index, path of the file holding the data).

    Official headers are read strictly. Other ``RPA-*`` headers (modified engines) and,
    with ``try_harder``, any header go through :mod:`rpa2src.deobf.archive`.
    """
    if path.suffix.lower() == ".rpi":
        data_path = path.with_suffix(".rpa")
        size = data_path.stat().st_size if data_path.exists() else None
        return rpa.read_rpi(path.read_bytes(), size), data_path
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(rpa.HEADER_PEEK)
        if rpa.detect(head) is None:
            index = _plugin_index(f, size, head)
            if index is not None:
                return index, path
            if head.startswith(b"RPA-") or try_harder:
                from rpa2src.deobf import archive

                return archive.read_index(f, size), path
            raise FormatError(
                f"{path.name}: unknown archive header {head[:12]!r}",
                code="ARC010",
                hint="the game may use a custom archive format; try --try-harder or --inject",
            )
        return rpa.read_index(f, size), path


def _plugin_index(f: BinaryIO, size: int, head: bytes) -> rpa.RpaIndex | None:
    from rpa2src import plugins

    for name, strategy in plugins.registry().archive_strategies:
        f.seek(0)
        try:
            index = strategy(f, size, head)
        except Exception as e:
            raise FormatError(f"plugin {name} failed on this archive: {e!r}",
                              code="PLG010") from e
        if index is None:
            continue
        for entry, segs in index.entries.items():
            for s in segs:
                if s.offset < 0 or s.length < 0 or s.offset + s.data_length > size:
                    raise FormatError(f"plugin {name}: entry {entry!r} points outside the "
                                      "archive", code="ARC004")
        index.plugin = name
        index.note = index.note or f"read by plugin {name}"
        return index
    return None


class RpaSource:
    def __init__(self, path: Path, label: str, try_harder: bool = False) -> None:
        self.path = path
        self.id = f"rpa:{label}"
        self.index, self.data_path = open_index(path, try_harder)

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
