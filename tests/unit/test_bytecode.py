"""Python modules shipped only as bytecode (PRJ020) and the importer convert adds for them."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from rpa2src.api import open_game
from rpa2src.errors import Rpa2SrcError
from rpa2src.pipeline.convert import ConvertOptions, convert
from rpa2src.project.bytecode import SHIM, SHIM_PATH, bytecode_only
from rpa2src.verify import open_sdk
from rpa2src.verify.sdk import compile_project


def test_bytecode_only() -> None:
    assert bytecode_only([
        "saga/__init__.pyc", "saga/art.pyc", "both.py", "both.pyc", "BOTH2.PY", "both2.pyc",
        "old.pyo", "__pycache__/x.cpython-312.pyc", "pkg/__pycache__/y.pyc", "script.rpyc",
        "python-packages/lib.pyc",
    ]) == ["old.pyo", "python-packages/lib.pyc", "saga/__init__.pyc", "saga/art.pyc"]


def test_convert_adds_the_importer(make_game: Callable[..., Path], tmp_path: Path) -> None:
    root = make_game("Bytecode-pc", version="8.3.7")
    (root / "game" / "saga").mkdir()
    (root / "game" / "saga" / "__init__.pyc").write_bytes(b"\x61\x0d\x0d\x0a" + bytes(12))
    (root / "game" / "tools.py").write_text("X = 1\n")
    (root / "game" / "tools.pyc").write_bytes(b"\x61\x0d\x0d\x0a" + bytes(12))
    out = tmp_path / "proj"
    res = convert(open_game(root), ConvertOptions(out, jobs=1))
    prj = [d for d in res.diagnostics if d.code == "PRJ020"]
    assert len(prj) == 1 and "1 Python module(s)" in prj[0].message
    assert "saga/__init__.pyc" in prj[0].message
    assert (out / "game" / SHIM_PATH).read_text("utf-8") == SHIM
    rec = next(f for f in res.files if f["path"] == f"game/{SHIM_PATH}")
    assert rec["kind"] == "generated"
    assert "Files added by rpa2src" in (out / ".rpa2src" / "report.md").read_text("utf-8")

    # nothing to do: no file is added
    (root / "game" / "saga" / "__init__.py").write_text("")
    out2 = tmp_path / "proj2"
    res = convert(open_game(root), ConvertOptions(out2, jobs=1))
    assert "PRJ020" not in {d.code for d in res.diagnostics}
    assert not (out2 / "game" / SHIM_PATH).exists()


# -- In a real SDK (opt-in): the importer has to work on every supported engine ------------


def _real_sdks() -> list[Path]:
    value = os.environ.get("RPA2SRC_TEST_SDK", "")
    return [Path(p) for p in value.split(os.pathsep) if p and (Path(p) / "renpy.py").exists()]


def _sdk_python(sdk: Path) -> Path:
    for name in ("py3-linux-x86_64", "py2-linux-x86_64", "linux-x86_64"):
        for exe in (sdk / "lib" / name / "python", sdk / "lib" / name / "pythonw"):
            if exe.is_file():
                return exe
    pytest.skip(f"no Linux Python in {sdk}")


TEST_RPY = '''\
python early hide:
    import bcpkg.sub
    if bcpkg.sub.Y != 42 or bcpkg.helper() != "ok":
        raise Exception("bytecode import is broken")

init python:
    import bcpkg
    import bcflat
    assert bcflat.Z == 7
'''


@pytest.mark.skipif(not _real_sdks(), reason="set RPA2SRC_TEST_SDK to run with real SDKs")
@pytest.mark.parametrize("sdk_path", _real_sdks(), ids=lambda p: p.name)
def test_importer_in_real_sdk(sdk_path: Path, tmp_path: Path) -> None:
    sdk = open_sdk(sdk_path)
    project = tmp_path / "project"
    game = project / "game"
    (game / "bcpkg").mkdir(parents=True)
    (game / "bcpkg" / "__init__.py").write_text("X = 41\ndef helper():\n    return 'ok'\n")
    (game / "bcpkg" / "sub.py").write_text("from . import X\nY = X + 1\n")
    (game / "bcflat.py").write_text("Z = 7\n")
    sources = [game / "bcpkg" / "__init__.py", game / "bcpkg" / "sub.py", game / "bcflat.py"]
    # sourceless bytecode next to where the source was, compiled by the SDK's own Python
    # (by hand: the 6.x SDKs ship a stdlib without py_compile)
    script = ("import sys, marshal\n"
              "try:\n"
              "    from importlib.util import MAGIC_NUMBER as magic\n"
              "    pad = b'\\0' * 12\n"
              "except ImportError:\n"
              "    import imp\n"
              "    magic, pad = imp.get_magic(), b'\\0' * 4\n"
              "for f in sys.argv[1:]:\n"
              "    code = compile(open(f).read(), f, 'exec')\n"
              "    out = open(f + 'c', 'wb')\n"
              "    out.write(magic + pad + marshal.dumps(code))\n"
              "    out.close()\n")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    stdlib = sdk.root / "lib" / "pythonlib2.7"
    if stdlib.is_dir():
        env["PYTHONPATH"] = str(stdlib)
    subprocess.run([str(_sdk_python(sdk.root)), "-S", "-c", script, *map(str, sources)],
                   check=True, cwd=tmp_path, env=env)
    for src in sources:
        src.unlink()
    (game / "test.rpy").write_text(TEST_RPY)

    with pytest.raises(Rpa2SrcError):  # a stock engine does not import bytecode
        compile_project(sdk, project, timeout=600)
    (game / SHIM_PATH).write_text(SHIM)
    compile_project(sdk, project, timeout=600)
