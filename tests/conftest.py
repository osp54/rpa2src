from __future__ import annotations

import pickle
import zlib
from collections.abc import Callable
from pathlib import Path

import pytest

from rpa2src.formats import rpa


def build_game(root: Path, *, version: str = "7.4.11") -> Path:
    """A synthetic distribution: engine stub, loose files and three archive versions."""
    major, minor, patch = version.split(".")
    (root / "renpy").mkdir(parents=True)
    (root / "renpy" / "__init__.py").write_text(
        f"version_tuple = ({major}, {minor}, {patch}, vc_version)\n")
    (root / "lib" / ("py3-linux-x86_64" if int(major) >= 8 else "py2-linux-x86_64")).mkdir(
        parents=True)
    (root / "MyVN.sh").write_text("#!/bin/sh\n")
    (root / "MyVN.exe").write_bytes(b"MZ")
    game = root / "game"
    (game / "gui").mkdir(parents=True)
    (game / "gui" / "textbox.png").write_bytes(b"\x89PNG\r\n\x1a\nLOOSE")
    (game / "script_version.txt").write_text(f"({major}, {minor}, {patch})")
    (game / "saves").mkdir()
    (game / "saves" / "1-1-LT1.save").write_bytes(b"save")
    (game / ".hidden").write_bytes(b"x")
    (game / "archive.rpa").write_bytes(rpa.write_archive({
        "gui/textbox.png": b"\x89PNG\r\n\x1a\nARCHIVE",
        "images/bg park.png": b"\x89PNG\r\n\x1a\nPARK",
        "audio/theme.ogg": b"OggS" + b"\0" * 2000,
        "script.rpyc": b"RENPY RPC2fake",
        "tl/russian/script.rpyc": b"RENPY RPC2tl",
    }))
    (game / "zz.rpa").write_bytes(rpa.write_archive({
        "images/bg park.png": b"\x89PNG\r\n\x1a\nZZWINS",
        "Images/Eileen.PNG": b"\x89PNG\r\n\x1a\nEILEEN",
    }, version=rpa.RPA2))
    # RPA-1.0 pair: index in old.rpi, data in old.rpa. A prefix counts in the length, as
    # in Ren'Py's SubFile: (9, 13, b"PFX:") is "PFX:" and the 9 bytes at offset 9.
    data = b"OLDDATA-1" + b"OLDDATA-2" + b"NEXT"
    (game / "old.rpa").write_bytes(data)
    (game / "old.rpi").write_bytes(zlib.compress(pickle.dumps(
        {"old/one.txt": [(0, 9)], "old/two.txt": [(9, 13, b"PFX:")]}, 2)))
    return root


@pytest.fixture
def game_root(tmp_path: Path) -> Path:
    return build_game(tmp_path / "MyVN-1.0-pc")


@pytest.fixture
def make_game(tmp_path: Path) -> Callable[..., Path]:
    def make(name: str = "Game-pc", **kw: str) -> Path:
        return build_game(tmp_path / name, **kw)
    return make
