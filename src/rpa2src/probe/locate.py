"""Locate: turn a user-supplied path into a game layout (docs/DESIGN.md §5.3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from rpa2src.errors import InputError

Kind = Literal["game", "archives", "rpyc"]
SCRIPT_EXTS = (".rpa", ".rpi", ".rpyc", ".rpymc", ".rpy")


@dataclass(frozen=True)
class GameLayout:
    kind: Kind
    root: Path                       # game root (contains game/) or the folder of bare files
    game_dir: Path | None            # the game/ directory, if any
    platform: str                    # "pc", "mac", "android", "web", "zip", "bare", ...
    title: str
    executable: Path | None = None   # launcher to run the game (inject mode)
    files: tuple[Path, ...] = ()     # for kind "archives"/"rpyc": the explicit files
    # what the user pointed at when ``root`` is a temporary unpacked copy (apk, zip, web)
    source: Path | None = None
    keep: Any = field(default=None, compare=False, repr=False)  # owns the temporary copy

    @property
    def input_path(self) -> Path:
        """The input as the user gave it: names outputs and is recorded in manifests."""
        return self.source or self.root

    def sibling(self, suffix: str) -> Path:
        """``<input>-src``-style path next to the input (``MyVN.apk`` → ``MyVN-src``)."""
        inp = self.input_path
        if inp.name == "game.zip":  # a web build's game.zip: name after its folder
            inp = inp.parent
        name = inp.name
        if self.source is not None and inp.is_file():
            from rpa2src.probe.stage import TAR_SUFFIXES, ZIP_SUFFIXES

            for ext in (*TAR_SUFFIXES, *ZIP_SUFFIXES):
                if name.lower().endswith(ext):
                    name = name[: -len(ext)]
                    break
        return inp.parent / f"{name}{suffix}"


def _looks_like_game_dir(d: Path) -> bool:
    try:
        return any(p.suffix.lower() in SCRIPT_EXTS for p in d.iterdir())
    except OSError:
        return False


def _find_executable(root: Path) -> Path | None:
    exes = sorted(p for p in root.glob("*.exe") if not p.stem.endswith("-32"))
    if exes:
        return exes[0]
    shs = sorted(root.glob("*.sh"))
    return shs[0] if shs else None


def _title_for(root: Path, executable: Path | None) -> str:
    if executable is not None:
        return executable.stem
    if root.name.endswith(".app"):
        return root.name[:-4]
    return root.name


def _game_root(root: Path, platform: str = "pc") -> GameLayout:
    exe = _find_executable(root)
    title = _title_for(root, exe)
    if platform == "mac":
        app = root.parents[2]
        title = app.name[:-4] if app.name.endswith(".app") else title
        macos = app / "Contents" / "MacOS"
        exe = next(iter(sorted(macos.iterdir())), None) if macos.is_dir() else None
    return GameLayout("game", root, root / "game", platform, title, exe)


def _staged(path: Path, platform: str | None, source: Path | None = None) -> GameLayout:
    from rpa2src.probe.stage import stage

    st = stage(path, platform)
    return GameLayout("game", st.root, st.root / "game", st.platform, st.title,
                      source=source or path, keep=st.keep)


def locate(path: Path) -> GameLayout:
    """Understand ``path``: a game root, game/, a folder inside a game, an .exe/.sh,
    an .app bundle, a single .rpa/.rpi, a single .rpyc, or a folder of bare files."""
    path = path.expanduser()
    if not path.exists():
        raise InputError(f"no such file or directory: {path}", code="IN000")
    path = path.resolve()

    if path.is_file():
        suffix = path.suffix.lower()
        if suffix in (".rpa", ".rpi"):
            return GameLayout("archives", path.parent, None, "archive", path.stem, files=(path,))
        if suffix in (".rpyc", ".rpymc"):
            return GameLayout("rpyc", path.parent, None, "rpyc", path.stem, files=(path,))
        if suffix in (".exe", ".sh", ".py") and (path.parent / "game").is_dir():
            return _game_root(path.parent)
        from rpa2src.probe.stage import is_tar_name

        if suffix in (".apk", ".aab", ".zip") or is_tar_name(path.name):
            return _staged(path, "web" if path.name == "game.zip" else None)
        raise InputError(f"{path.name}: not a Ren'Py game, archive or script", code="IN001")

    from rpa2src.probe.stage import is_web_build

    if is_web_build(path):
        return _staged(path / "game.zip", "web", source=path)

    if path.name.endswith(".app"):
        autorun = path / "Contents" / "Resources" / "autorun"
        if (autorun / "game").is_dir():
            return _game_root(autorun, "mac")

    # A game root, game/ itself, or a folder somewhere inside a game.
    for cand in [path, *path.parents][:8]:
        if (cand / "game").is_dir() and (
            _looks_like_game_dir(cand / "game") or (cand / "renpy").is_dir()
        ):
            if cand.name == "autorun" and cand.parent.name == "Resources":
                return _game_root(cand, "mac")
            return _game_root(cand)
        if cand.name == "game" and _looks_like_game_dir(cand):
            return _game_root(cand.parent)

    if _looks_like_game_dir(path):
        return GameLayout("game", path, path, "bare", path.name)

    raise InputError(
        f"{path}: no Ren'Py game found (no game/ folder with .rpa/.rpyc files)", code="IN001"
    )
