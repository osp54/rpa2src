from __future__ import annotations

from pathlib import Path

import pytest

from rpa2src.vfs.overlay import find_archives, mount
from rpa2src.vfs.safepath import resolve_inside, sanitize


def test_overlay_order(game_root: Path) -> None:
    vfs = mount(game_root / "game", label_root=game_root)
    # loose beats archive
    assert vfs.open("gui/textbox.png").read().endswith(b"LOOSE")
    # zz.rpa beats archive.rpa (descending name order)
    assert vfs.open("images/bg park.png").read().endswith(b"ZZWINS")
    # case-insensitive lookup
    assert vfs.get("images/eileen.png") is not None
    # prefix segments (RPA-1.0 with prefix)
    assert vfs.open("old/two.txt").read() == b"PFX:OLDDATA-2"
    assert vfs.open("old/one.txt").read() == b"OLDDATA-1"
    # dotfiles are invisible, archives are not files
    assert vfs.get(".hidden") is None and vfs.get("archive.rpa") is None
    losers = {(s.loser.logical, s.loser.source_id) for s in vfs.shadowed}
    assert ("gui/textbox.png", "rpa:game/archive.rpa") in losers
    assert ("images/bg park.png", "rpa:game/archive.rpa") in losers
    assert not vfs.diagnostics


def test_force_archives(game_root: Path) -> None:
    vfs = mount(game_root / "game", force_archives=True, label_root=game_root)
    assert vfs.open("gui/textbox.png").read().endswith(b"ARCHIVE")


def test_find_archives_order(game_root: Path) -> None:
    names = [p.name for _, _, p in find_archives(game_root / "game")]
    assert names == ["zz.rpa", "old.rpi", "old.rpa", "archive.rpa"]


def test_broken_archive_is_reported(game_root: Path) -> None:
    (game_root / "game" / "bad.rpa").write_bytes(b"ALT-1.0 whatever")
    vfs = mount(game_root / "game", label_root=game_root)
    assert [d.code for d in vfs.diagnostics] == ["ARC010"]
    assert vfs.get("images/bg park.png") is not None


@pytest.mark.parametrize("raw,expected", [
    ("images/bg.png", "images/bg.png"),
    ("../../etc/passwd", "__/__/etc/passwd"),
    ("/abs/path", "abs/path"),
    ("C:\\win\\x.png", "C_/win/x.png"),
    ("con.txt", "_con.txt"),
    ("a/trailing. ", "a/trailing"),
    ("we|rd?.png", "we_rd_.png"),
    ("", "_"),
])
def test_sanitize(raw: str, expected: str) -> None:
    assert sanitize(raw)[0] == expected


def test_resolve_inside_symlink(tmp_path: Path) -> None:
    (tmp_path / "out").mkdir()
    (tmp_path / "elsewhere").mkdir()
    try:
        (tmp_path / "out" / "link").symlink_to(tmp_path / "elsewhere")
    except OSError:
        pytest.skip("symlinks not permitted here")
    with pytest.raises(ValueError):
        resolve_inside(tmp_path / "out", "link/file")
    assert resolve_inside(tmp_path / "out", "a/b") == (tmp_path / "out" / "a" / "b").resolve()


@pytest.mark.parametrize("bad", ["", "../x", "a/../../x", "/etc/passwd", "C:/x", "a/b:ads",
                                 "a\\..\\x"])
def test_resolve_inside_rejects(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError):
        resolve_inside(tmp_path, bad)


def test_prefix_counts_in_the_length(tmp_path: Path) -> None:
    """Ren'Py's SubFile: (offset, length, prefix) is the prefix and length-len(prefix) bytes."""
    import pickle
    import zlib

    game = tmp_path / "game"
    game.mkdir()
    (game / "a.rpa").write_bytes(b"0123456789")
    (game / "a.rpi").write_bytes(zlib.compress(pickle.dumps(
        {"x.txt": [(2, 7, b"AB")], "short.txt": [(0, 1, b"XYZ")]}, 2)))
    vfs = mount(game, label_root=tmp_path)
    assert vfs.open("x.txt").read() == b"AB23456"
    assert vfs.open("short.txt").read() == b"X"
    entry = vfs.get("x.txt")
    assert entry is not None and entry.size == 7
