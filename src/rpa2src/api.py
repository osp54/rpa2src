"""Public facade: open_game() and friends (DESIGN §5.13)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rpa2src.errors import InputError
from rpa2src.probe.locate import GameLayout, locate
from rpa2src.probe.version import RenpyVersion, detect_version
from rpa2src.vfs.overlay import GameVFS, mount, mount_archives


@dataclass
class Game:
    layout: GameLayout
    renpy: RenpyVersion
    vfs: GameVFS

    @property
    def root(self) -> Path:
        return self.layout.root

    @property
    def input_path(self) -> Path:
        """What the user pointed at (``root`` may be a temporary unpacked copy)."""
        return self.layout.input_path

    def close(self) -> None:
        """Remove the temporary unpacked copy of a zip/apk/web input, if any."""
        from rpa2src.probe.stage import release

        release(self.layout.keep)

    @property
    def title(self) -> str:
        return self.layout.title

    @property
    def platform(self) -> str:
        return self.layout.platform


def open_game(path: str | Path, *, force_archives: bool = False,
              try_harder: bool = False) -> Game:
    """Locate + Probe + Mount. Reads headers and indexes only; writes nothing."""
    layout = locate(Path(path))
    if layout.kind == "archives":
        version = RenpyVersion(None, None, "none")
        return Game(layout, version, mount_archives(list(layout.files), try_harder))
    if layout.kind == "rpyc":
        raise InputError(
            f"{layout.files[0].name} is a single compiled script", code="IN002",
            hint="use `rpa2src decompile` for single .rpyc files",
        )
    assert layout.game_dir is not None
    version = detect_version(layout.root, layout.game_dir)
    # TODO(profiles): old engines only scan the top of game/ for archives; pin the exact
    # version once profiles exist. Nested archives in old games are rare, so scan recursively.
    vfs = mount(
        layout.game_dir,
        recursive_archives=True,
        force_archives=force_archives,
        label_root=layout.root,
        try_harder=try_harder,
    )
    return Game(layout, version, vfs)
