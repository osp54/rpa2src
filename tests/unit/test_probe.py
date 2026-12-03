from __future__ import annotations

from pathlib import Path

import pytest

from rpa2src.errors import InputError
from rpa2src.probe.locate import locate
from rpa2src.probe.version import detect_version


def test_locate_variants(game_root: Path) -> None:
    for p in [game_root, game_root / "game", game_root / "game" / "gui",
              game_root / "MyVN.sh"]:
        lay = locate(p)
        assert lay.kind == "game" and lay.root == game_root.resolve()
        assert lay.title == "MyVN"
    assert locate(game_root / "game" / "zz.rpa").kind == "archives"


def test_locate_mac(tmp_path: Path) -> None:
    autorun = tmp_path / "MyVN.app" / "Contents" / "Resources" / "autorun"
    (autorun / "game").mkdir(parents=True)
    (autorun / "game" / "script.rpyc").write_bytes(b"x")
    (tmp_path / "MyVN.app" / "Contents" / "MacOS").mkdir()
    (tmp_path / "MyVN.app" / "Contents" / "MacOS" / "MyVN").write_bytes(b"")
    lay = locate(tmp_path / "MyVN.app")
    assert lay.platform == "mac" and lay.title == "MyVN"
    assert lay.executable is not None and lay.executable.name == "MyVN"


def test_locate_errors(tmp_path: Path) -> None:
    with pytest.raises(InputError):
        locate(tmp_path / "missing")
    with pytest.raises(InputError):
        locate(tmp_path)


def test_version(make_game) -> None:  # type: ignore[no-untyped-def]
    root = make_game("A", version="7.4.11")
    v = detect_version(root, root / "game")
    assert v.version == (7, 4, 11) and v.python == 2 and v.confidence == "high"
    root = make_game("B", version="8.3.4")
    v = detect_version(root, root / "game")
    assert v.version == (8, 3, 4) and v.python == 3


def test_version_fallbacks(tmp_path: Path) -> None:
    (tmp_path / "game").mkdir()
    (tmp_path / "log.txt").write_text("Ren'Py 6.15.7.374\n")
    v = detect_version(tmp_path, tmp_path / "game")
    assert v.version == (6, 15, 7) and not v.supported
    (tmp_path / "log.txt").unlink()
    v = detect_version(tmp_path, tmp_path / "game")
    assert v.version is None and v.confidence == "none"


@pytest.mark.parametrize(("lib", "expected", "confidence"), [
    ("py3-linux-x86_64", (8, 0, 3), "high"),
    ("python2.7", (7, 5, 3), "high"),
    (None, (7, 5, 3), "medium"),
])
def test_version_py2_py3_branches(
    tmp_path: Path, lib: str | None, expected: tuple[int, int, int], confidence: str
) -> None:
    (tmp_path / "renpy").mkdir()
    (tmp_path / "renpy" / "__init__.py").write_text(
        "if PY2:\n    version_tuple = (7, 5, 3, vc_version)\n"
        "else:\n    version_tuple = (8, 0, 3, vc_version)\n"
    )
    if lib:
        (tmp_path / "lib" / lib).mkdir(parents=True)
    v = detect_version(tmp_path, None)
    assert v.version == expected
    assert v.confidence == confidence
