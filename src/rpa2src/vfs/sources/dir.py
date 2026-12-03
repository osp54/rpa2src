"""Loose files on disk (Ren'Py's filesystem search path)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from rpa2src.vfs.entry import Entry, LooseFile, normalize_logical

ARCHIVE_EXTS = (".rpa", ".rpi")


def walk_loose(game_dir: Path) -> Iterator[tuple[str, Path]]:
    """Yield (relative path, absolute path) like renpy.loader.walkdir: skip dot-names."""
    stack = [game_dir]
    while stack:
        d = stack.pop()
        try:
            it = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            continue
        for de in it:
            if de.name.startswith("."):
                continue
            if de.is_dir(follow_symlinks=False):
                stack.append(Path(de.path))
            elif de.is_file(follow_symlinks=False):
                p = Path(de.path)
                yield p.relative_to(game_dir).as_posix(), p


class DirSource:
    def __init__(self, game_dir: Path, label: str = "game") -> None:
        self.game_dir = game_dir
        self.id = f"dir:{label}"

    def entries(self) -> Iterator[Entry]:
        for rel, path in walk_loose(self.game_dir):
            if rel.lower().endswith(ARCHIVE_EXTS):
                continue
            yield Entry(
                logical=normalize_logical(rel),
                raw_name=rel,
                size=path.stat().st_size,
                origin=LooseFile(path),
                source_id=self.id,
            )
