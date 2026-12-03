"""OverlayVFS: the set of files a Ren'Py game sees, resolved like renpy.loader.

Rules (docs/FORMATS.md §2):
1. loose files beat archives, unless config.force_archives;
2. archives are tried in descending (stem, ext, path) order; the first one with the file wins;
3. lookup is case-insensitive with NFC normalization;
4. losers are recorded as shadowed.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from rpa2src import diagnostics as dg
from rpa2src.errors import FormatError
from rpa2src.vfs.entry import Entry, lookup_key, normalize_logical
from rpa2src.vfs.reader import open_entry
from rpa2src.vfs.sources.dir import DirSource, walk_loose
from rpa2src.vfs.sources.rpa import RpaSource


@dataclass(frozen=True)
class Shadow:
    loser: Entry
    winner: Entry


@dataclass
class GameVFS:
    game_dir: Path | None
    try_harder: bool = False
    archives: list[RpaSource] = field(default_factory=list)
    broken_archives: list[tuple[Path, FormatError]] = field(default_factory=list)
    diagnostics: list[dg.Diagnostic] = field(default_factory=list)
    _winners: dict[str, Entry] = field(default_factory=dict)
    shadowed: list[Shadow] = field(default_factory=list)

    def walk(self, prefix: str = "") -> Iterator[Entry]:
        """Winning entries, sorted by logical path, optionally under ``prefix``."""
        pkey = lookup_key(prefix)
        for e in sorted(self._winners.values(), key=lambda e: e.logical):
            if e.key.startswith(pkey):
                yield e

    def all_entries(self) -> Iterator[tuple[Entry, Entry | None]]:
        """Every entry including shadowed ones, as (entry, winner-if-shadowed)."""
        for e in self.walk():
            yield e, None
        for s in self.shadowed:
            yield s.loser, s.winner

    def get(self, name: str) -> Entry | None:
        return self._winners.get(lookup_key(normalize_logical(name)))

    def open(self, name: str) -> BinaryIO:
        e = self.get(name)
        if e is None:
            raise FileNotFoundError(name)
        return open_entry(e)

    def __len__(self) -> int:
        return len(self._winners)

    def prefer(self, entry: Entry) -> None:
        """Make ``entry`` the winner for its path; the previous winner becomes shadowed."""
        prev = self._winners.get(entry.key)
        self._winners[entry.key] = entry
        if prev is not None and prev is not entry:
            self.shadowed.append(Shadow(prev, entry))

    def apply_dump(self, entries: Iterable[Entry], *, override: bool = False
                   ) -> dict[str, Entry]:
        """Add a dump: new paths always; existing ones only with ``override``.

        Returns the dump's entries by key, so callers can prefer them per file.
        """
        dump: dict[str, Entry] = {}
        for e in entries:
            dump[e.key] = e
            if override or e.key not in self._winners:
                self.prefer(e)
        return dump

    def _add(self, entries: Iterable[Entry]) -> None:
        for e in entries:
            prev = self._winners.get(e.key)
            if prev is None:
                self._winners[e.key] = e
            else:
                self.shadowed.append(Shadow(e, prev))


def find_archives(game_dir: Path, recursive: bool = True) -> list[tuple[str, str, Path]]:
    """Archive files as Ren'Py's arc_files: (stem, ext, path), in lookup order."""
    found: list[tuple[str, str, Path]] = []
    if recursive:
        candidates: Iterable[tuple[str, Path]] = walk_loose(game_dir)
    else:
        candidates = ((p.name, p) for p in sorted(game_dir.iterdir()) if p.is_file())
    for rel, path in candidates:
        stem, _, ext = rel.rpartition(".")
        ext = "." + ext.lower()
        if ext in (".rpa", ".rpi"):
            found.append((stem, ext, path))
    found.sort(key=lambda t: (t[0], t[1], str(t[2])), reverse=True)
    return found


def _mount_archives(vfs: GameVFS, paths: Iterable[tuple[Path, str]]) -> None:
    for path, label in paths:
        if path.suffix.lower() == ".rpa" and path.with_suffix(".rpi").exists():
            # RPA-1.0 data file; its index (.rpi) is mounted instead.
            with path.open("rb") as f:
                if not f.read(8).startswith(b"RPA-"):
                    continue
        try:
            src = RpaSource(path, label, vfs.try_harder)
        except FormatError as e:
            vfs.broken_archives.append((path, e))
            vfs.diagnostics.append(
                dg.error(e.code, str(e), path=label, hint=getattr(e, "hint", None))
            )
            continue
        except OSError as e:
            vfs.broken_archives.append((path, FormatError(str(e))))
            vfs.diagnostics.append(dg.error("ARC000", f"cannot read archive: {e}", path=label))
            continue
        if src.index.note:
            standard = src.index.version.startswith("RPA-")
            vfs.diagnostics.append(dg.info(
                "ARC013" if src.index.plugin else "ARC011" if standard else "ARC012",
                f"non-standard archive {src.index.version!r} read: {src.index.note}",
                path=label))
        for name in src.index.lossy_names:
            vfs.diagnostics.append(
                dg.warning("ARC020", f"non-UTF-8 name decoded as latin-1: {name!r}", path=label)
            )
        vfs.archives.append(src)


def mount(
    game_dir: Path,
    *,
    recursive_archives: bool = True,
    force_archives: bool = False,
    label_root: Path | None = None,
    try_harder: bool = False,
) -> GameVFS:
    """Mount a game directory: loose files + all archives, resolved like the engine."""
    label_root = label_root or game_dir.parent
    vfs = GameVFS(game_dir, try_harder)

    def label(p: Path) -> str:
        try:
            return p.relative_to(label_root).as_posix()
        except ValueError:
            return p.name

    _mount_archives(
        vfs, ((p, label(p)) for _, _, p in find_archives(game_dir, recursive_archives))
    )
    loose = list(DirSource(game_dir, label(game_dir)).entries())
    archive_entries = [e for src in vfs.archives for e in src.entries()]
    if force_archives:
        vfs._add(archive_entries)
        vfs._add(loose)
    else:
        vfs._add(loose)
        vfs._add(archive_entries)
    return vfs


def mount_archives(paths: list[Path], try_harder: bool = False) -> GameVFS:
    """Mount standalone archives, in the engine's lookup order."""
    vfs = GameVFS(None, try_harder)
    ordered = sorted(paths, key=lambda p: (p.stem, p.suffix.lower(), str(p)), reverse=True)
    _mount_archives(vfs, ((p, p.name) for p in ordered))
    vfs._add(e for src in vfs.archives for e in src.entries())
    return vfs
