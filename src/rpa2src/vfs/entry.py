"""VFS entries: a logical file as Ren'Py sees it, plus where its bytes come from."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from rpa2src.formats.rpa import Segment


@dataclass(frozen=True)
class LooseFile:
    path: Path


@dataclass(frozen=True)
class ArchiveMember:
    archive: Path
    segments: tuple[Segment, ...]


Origin = LooseFile | ArchiveMember


@dataclass(frozen=True)
class Entry:
    logical: str          # "images/bg park.png" — relative to game/, forward slashes
    raw_name: str         # as stored in the source (index key or relative path)
    size: int
    origin: Origin
    source_id: str        # "dir:game", "rpa:game/images.rpa"

    @property
    def key(self) -> str:
        return lookup_key(self.logical)


def lookup_key(name: str) -> str:
    """Ren'Py's case-insensitive lookup key: NFC(lower(name)) (renpy.loader.lower_map)."""
    return unicodedata.normalize("NFC", name.replace("\\", "/").lower())


def normalize_logical(name: str) -> str:
    """Normalize a name to the logical form used everywhere: forward slashes, NFC, no './'."""
    name = unicodedata.normalize("NFC", name.replace("\\", "/"))
    while name.startswith("./"):
        name = name[2:]
    return name
