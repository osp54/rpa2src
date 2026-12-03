"""Packed distributions: Android (.apk/.aab), web builds (game.zip), zipped or tarred builds.

The game's part of the zip is unpacked into a private temporary folder laid out like a PC
game (``<tmp>/game/…``, plus the engine files version detection reads), and everything
downstream works on that folder. The folder lives until the process exits (or
``Game.close()``): mounts made later from the same game keep reading from it.

Web builds keep large media next to ``game.zip`` (``<web>/game/…``) for progressive
download; they are merged in. Android packs every path component with an ``x-`` prefix
(``assets/x-game/x-images/x-bg.png``) so that aapt keeps names starting with ``_`` or
``.``; split APKs and asset packs use plain ``assets/game/``. Members are written through
the same path checks as any output, symlinks are not created, and the total size is
checked against free space.
"""

from __future__ import annotations

import re
import shutil
import stat
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Any

from rpa2src.errors import InputError
from rpa2src.vfs.safepath import resolve_inside

ZIP_SUFFIXES = (".apk", ".aab", ".zip")
_SCRIPTS = (".rpa", ".rpi", ".rpyc", ".rpymc", ".rpy")
_ANDROID = re.compile(r"^(?P<prefix>(?:[^/]+/)*?assets/)(?P<x>x-)?game/")
# what the version probe reads; a compiled-only engine has just the .pyc/.pyo
_ENGINE_FILES = re.compile(
    r"^renpy/(?:__pycache__/)?(?:vc_version|__init__)(?:\.[\w-]+)?\.py[co]?$")
# written by the web build for its progressive downloader; not part of the game
_WEB_ONLY = "game/renpyweb_remote_files.txt"


# Staged copies stay alive until exit even if their Game object is dropped: VFS entries
# made from them (re-mounts in convert and verify) only hold paths.
_ALIVE: list[tempfile.TemporaryDirectory[str]] = []


def release(keep: tempfile.TemporaryDirectory[str] | None) -> None:
    """Remove a staged copy now (``Game.close()``)."""
    if keep is None:
        return
    if keep in _ALIVE:
        _ALIVE.remove(keep)
    keep.cleanup()


@dataclass
class Staged:
    root: Path              # laid out like a PC game: root/game/...
    platform: str           # "android", "web", "zip"
    title: str
    keep: tempfile.TemporaryDirectory[str]


def is_web_build(path: Path) -> bool:
    return (path / "game.zip").is_file() and (path / "index.html").is_file()


def _plan_android(names: list[str]) -> dict[str, str]:
    plan: dict[str, str] = {}
    for name in names:
        m = _ANDROID.match(name)
        if not m:
            continue
        rest = name[m.end():]
        parts = rest.split("/")
        if m.group("x"):
            parts = [p[2:] if p.startswith("x-") else p for p in parts]
        plan[name] = "game/" + "/".join(parts)
    return plan


def _plan_generic(names: list[str]) -> dict[str, str]:
    """A zip holding a game folder somewhere (``MyVN-1.0-pc/game/…``) or bare game files."""
    prefixes: set[str] = set()
    for name in names:
        low = name.lower()
        if not low.endswith(_SCRIPTS):
            continue
        parts = name.split("/")
        for i, part in enumerate(parts[:-1]):
            if part == "game":
                prefixes.add("/".join(parts[:i]) + "/" if i else "")
                break
    plan: dict[str, str] = {}
    if prefixes:
        prefix = min(prefixes, key=lambda p: (p.count("/"), p))
        for name in names:
            if not name.startswith(prefix):
                continue
            rel = name[len(prefix):]
            if rel == _WEB_ONLY:
                continue
            if rel.startswith("game/") or _ENGINE_FILES.match(rel) or rel == "log.txt":
                plan[name] = rel
            elif rel.startswith("lib/") and rel.count("/") >= 2:
                # only the folder names matter (they tell the Python generation)
                plan[name] = "lib/" + rel.split("/")[1] + "/"
        return plan
    if any(n.lower().endswith(_SCRIPTS) and "/" not in n for n in names):
        return {n: "game/" + n for n in names}
    return plan


TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")


def is_tar_name(name: str) -> bool:
    return name.lower().endswith(TAR_SUFFIXES)


@dataclass
class _Member:
    name: str
    size: int
    encrypted: bool
    ref: Any            # ZipInfo or TarInfo


class _Container:
    """The files of a zip or tar, read in storage order (cheap for compressed tars)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.zip: zipfile.ZipFile | None = None
        self.tar: tarfile.TarFile | None = None
        try:
            if is_tar_name(path.name):
                self.tar = tarfile.open(path)  # noqa: SIM115 (closed by close())
            else:
                self.zip = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, tarfile.TarError, OSError, EOFError) as e:
            raise InputError(f"{path.name}: not a readable zip/apk/tar ({e})",
                             code="IN010") from e

    def members(self) -> list[_Member]:
        out: list[_Member] = []
        if self.zip is not None:
            for i in self.zip.infolist():
                if i.is_dir() or stat.S_ISLNK(i.external_attr >> 16):
                    continue
                out.append(_Member(i.filename, i.file_size, bool(i.flag_bits & 0x1), i))
        else:
            assert self.tar is not None
            for t in self.tar.getmembers():
                if t.isfile():  # no links, devices or directories
                    out.append(_Member(t.name.removeprefix("./"), t.size, False, t))
        return [m for m in out if not PurePosixPath(m.name).is_absolute()]

    def open(self, m: _Member) -> IO[bytes]:
        if self.zip is not None:
            return self.zip.open(m.ref)
        assert self.tar is not None
        f = self.tar.extractfile(m.ref)
        if f is None:
            raise InputError(f"{self.path.name}: cannot read {m.name}", code="IN010")
        return f

    def close(self) -> None:
        if self.zip is not None:
            self.zip.close()
        if self.tar is not None:
            self.tar.close()


def stage(path: Path, platform: str | None = None) -> Staged:
    """Unpack the game's part of ``path`` (zip, apk/aab, tar) into a temporary folder."""
    box = _Container(path)
    try:
        members = {m.name: m for m in box.members()}
        names = sorted(members)
        plan = _plan_android(names)
        kind = "android"
        if not plan:
            plan = _plan_generic(names)
            kind = platform or ("tar" if box.tar is not None else "zip")
        if not any(t.startswith("game/") for t in plan.values()):
            hint = ("with Play Asset Delivery the game is in a separate split APK "
                    "(an asset pack): pass that one" if path.suffix.lower() == ".apk" else None)
            raise InputError(f"{path.name}: no Ren'Py game inside (no game/ folder or "
                             "assets/x-game/)", code="IN001", hint=hint)
        encrypted = [n for n in plan if members[n].encrypted]
        if encrypted:
            raise InputError(f"{path.name}: the zip is password-protected ({encrypted[0]})",
                             code="IN012")
        total = sum(members[n].size for n, t in plan.items() if not t.endswith("/"))
        keep = tempfile.TemporaryDirectory(prefix="rpa2src-stage-")
        _ALIVE.append(keep)
        root = Path(keep.name)
        free = shutil.disk_usage(root).free
        if total > free:
            release(keep)
            raise InputError(
                f"{path.name}: unpacking needs {total / 2**20:.0f} MiB of temporary space, "
                f"{free / 2**20:.0f} MiB free", code="IN011",
                hint="set TMPDIR to a folder on a larger disk, or unpack the file yourself")
        try:
            # storage order: a compressed tar is read once, front to back
            for m in members.values():
                target = plan.get(m.name)
                if target is None:
                    continue
                try:
                    dest = resolve_inside(root, target.rstrip("/"))
                except ValueError:
                    continue
                if target.endswith("/"):
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with box.open(m) as src, dest.open("wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
        except BaseException:
            release(keep)
            raise
    finally:
        box.close()
    if kind == "web":
        _merge_progressive(path.parent / "game", root / "game")
    if path.name == "game.zip":
        title = path.parent.name
    else:
        title = path.name
        for suffix in (*TAR_SUFFIXES, *ZIP_SUFFIXES):
            if title.lower().endswith(suffix):
                title = title[: -len(suffix)]
                break
    return Staged(root, kind, title, keep)


def _merge_progressive(src: Path, dest: Path) -> None:
    """Web builds keep images, music and video for progressive download next to game.zip
    (``<web>/game/…``; game.zip holds only placeholders). Those are the real files."""
    if not src.is_dir():
        return
    for p in sorted(src.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        try:
            target = resolve_inside(dest, p.relative_to(src).as_posix())
        except ValueError:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, target)
