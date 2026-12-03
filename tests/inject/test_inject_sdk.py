"""Injection against a real Ren'Py (opt-in): the payload runs inside the engine.

Skipped unless ``RPA2SRC_TEST_SDK`` names SDK directories (``os.pathsep``-separated).
A small game is compiled with the SDK and then "protected" the way real games do it:
compiled scripts are obfuscated and only readable through a patched
``Script.read_rpyc_data``; images are encrypted and served by ``config.file_open_callback``.
The SDK's own launcher then runs it with the injector installed.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from rpa2src.api import open_game
from rpa2src.formats import rpa
from rpa2src.injection import INJECTOR, InjectOptions
from rpa2src.pipeline.convert import ConvertOptions, convert


def _sdks() -> list[Path]:
    value = os.environ.get("RPA2SRC_TEST_SDK", "")
    return [Path(p) for p in value.split(os.pathsep) if p and (Path(p) / "renpy.sh").exists()]


pytestmark = [
    pytest.mark.skipif(not _sdks(), reason="set RPA2SRC_TEST_SDK to run with real SDKs"),
    pytest.mark.skipif(sys.platform == "win32", reason="uses the SDK's renpy.sh"),
]

KEY = 0x5A
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64  # only read as bytes, never decoded

PROTECT = r'''
python early:
    import io as _io
    import os as _os
    import renpy.script as _rs

    def _p_xor(data):
        return bytes(bytearray(b ^ 0x5A for b in bytearray(data)))

    if hasattr(_rs.Script, "read_rpyc_data"):
        _p_orig_read = _rs.Script.read_rpyc_data

        def _p_read(self, f, slot):
            head = f.read(8)
            f.seek(0)
            if head == b"PROTECT1":
                return _p_orig_read(self, _io.BytesIO(_p_xor(f.read()[8:])), slot)
            return _p_orig_read(self, f, slot)

        _rs.Script.read_rpyc_data = _p_read
    else:
        # Ren'Py 6.18: no RPC2 container; compiled files are read by load_file
        import zlib as _zlib
        _p_orig_load_file = _rs.Script.load_file

        def _p_load_file(self, dir, fn):
            if fn.endswith(".rpyc"):
                f = renpy.loader.load(fn)
                data = f.read()
                f.close()
                if data[:8] == b"PROTECT1":
                    return _rs.loads(_zlib.decompress(_p_xor(data[8:])))
            return _p_orig_load_file(self, dir, fn)

        _rs.Script.load_file = _p_load_file

    def _p_open(name):
        path = _os.path.join(config.gamedir, name)
        if _os.path.isfile(path):
            with open(path, "rb") as f:
                data = f.read()
            if data[:4] == b"ENC1":
                return _io.BytesIO(_p_xor(data[4:]))
        return None

    config.file_open_callback = _p_open
'''

SCRIPT = '''
define e = Character("Eileen")

label start:
    scene bg room
    e "You can only read this through the game."
    menu:
        "Stay":
            jump chapter_one
        "Leave":
            return
'''

CHAPTER = '''
label chapter_one:
    e "Chapter one, also obfuscated."
    return
'''


def _xor(data: bytes) -> bytes:
    return bytes(b ^ KEY for b in data)


def _env(home: Path) -> dict[str, str]:
    return {**os.environ, "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy",
            "HOME": str(home)}


def _build(sdk: Path, tmp: Path) -> Path:
    src = tmp / "src"
    (src / "game" / "chapters").mkdir(parents=True)
    (src / "game" / "00protect.rpy").write_text(PROTECT)
    (src / "game" / "script.rpy").write_text(SCRIPT)
    (src / "game" / "chapters" / "ch1.rpy").write_text(CHAPTER)
    (tmp / "home").mkdir()
    subprocess.run(["sh", str(sdk / "renpy.sh"), str(src), "compile"], check=True,
                   env=_env(tmp / "home"), capture_output=True, timeout=900)

    root = tmp / "Prot"
    game = root / "game"
    (game / "images").mkdir(parents=True)
    scripts = {}
    for p in sorted((src / "game").rglob("*.rpyc")):
        rel = p.relative_to(src / "game").as_posix()
        data = p.read_bytes()
        scripts[rel] = b"PROTECT1" + _xor(data) if rel != "00protect.rpyc" else data
    assert set(scripts) == {"00protect.rpyc", "script.rpyc", "chapters/ch1.rpyc"}
    (game / "scripts.rpa").write_bytes(rpa.write_archive(scripts))
    (game / "images" / "bg room.png").write_bytes(b"ENC1" + _xor(PNG))
    return root


@pytest.mark.parametrize("sdk", _sdks(), ids=lambda p: p.name)
def test_inject_real_engine(sdk: Path, tmp_path: Path) -> None:
    root = _build(sdk, tmp_path)
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))

    offline = convert(open_game(root), ConvertOptions(tmp_path / "offline"))
    assert offline.status == "partial"

    out = tmp_path / "proj"
    command = ["sh", str(sdk / "renpy.sh"), str(root)]
    res = convert(open_game(root), ConvertOptions(out, inject=InjectOptions(
        out, command=command, timeout=600)))
    assert res.status == "ok", [d.format() for d in res.diagnostics]
    script = (out / "game" / "script.rpy").read_text("utf-8")
    assert 'e "You can only read this through the game."' in script
    assert "jump chapter_one" in script
    assert "Chapter one" in (out / "game" / "chapters" / "ch1.rpy").read_text("utf-8")
    assert (out / "game" / "images" / "bg room.png").read_bytes() == PNG
    # the game folder is left exactly as it was
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before
    assert not (root / "game" / INJECTOR).exists()
