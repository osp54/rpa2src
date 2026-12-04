"""Decompiling game modules shipped as bytecode, and proving the source matches (PYC0xx)."""

from __future__ import annotations

import importlib.util
import json
import marshal
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from rpa2src import plugins, pyc
from rpa2src.api import open_game
from rpa2src.pipeline.convert import ConvertOptions, convert
from rpa2src.project.bytecode import SHIM_PATH

ORIGINAL = '''\
"""A module."""
import os


def f(x):
    pass
    if x:
        return 1
    return 2


class C:
    def g(self):
        return [i * 2 for i in range(3)]
'''
# what a decompiler typically prints: no `pass` (a NOP), `else:` after `return`
DECOMPILED = '''\
"""A module."""
import os

def f(x):
    if x:
        return 1
    else:
        return 2

class C:

    def g(self):
        return [i * 2 for i in range(3)]
'''
WRONG = ORIGINAL.replace("return 2", "return 3")


def _pyc(source: str, path: Path) -> Path:
    """Bytecode for the running Python, as a sourceless .pyc."""
    code = compile(source, path.name[:-1], "exec", dont_inherit=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(importlib.util.MAGIC_NUMBER + bytes(12) + marshal.dumps(code))
    return path


@pytest.fixture
def here() -> pyc.Interpreter:
    found = pyc.probe(Path(sys.executable))
    assert found is not None and found.version == sys.version_info[:2]
    return found


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    yield
    plugins.load((), entry_points=False)


def test_bytecode_version() -> None:
    assert pyc.bytecode_version(importlib.util.MAGIC_NUMBER) == sys.version_info[:2]
    assert pyc.bytecode_version(b"\x03\xf3\r\n") == (2, 7)
    assert pyc.bytecode_version(b"\xcb\r\r\n") == (3, 12)
    assert pyc.bytecode_version(b"PK\x03\x04") is None


def test_command_backend() -> None:
    p = Path("/x/a b.pyc")
    assert pyc.command_backend("pycdc").command(p) == ["pycdc", str(p)]  # type: ignore[misc]
    assert pyc.command_backend("dec --in {} -q").command(p) == [  # type: ignore[misc]
        "dec", "--in", str(p), "-q"]


@pytest.mark.parametrize(("source", "status", "detail"), [
    (ORIGINAL, "OK", "identical 0"),
    (DECOMPILED, "OK", "equivalent 0"),
    (WRONG, "DIFF", "<module>.co_consts"),
    ("def broken(:\n", "ERROR", "syntax error"),
])
def test_verify(here: pyc.Interpreter, tmp_path: Path, source: str, status: str,
                detail: str) -> None:
    compiled = _pyc(ORIGINAL, tmp_path / "mod.pyc")
    py = tmp_path / "mod.py"
    py.write_text(source)
    got = pyc.verify(here, [(compiled, py)])[py.resolve()]
    assert got[0] == status and got[1].startswith(detail), got


def test_verify_optimized_bytecode(here: pyc.Interpreter, tmp_path: Path) -> None:
    """`python -O` drops asserts; the source still matches at that level."""
    src = "def f(x):\n    assert x\n    return x\n"
    code = compile(src, "m.py", "exec", dont_inherit=True, optimize=1)
    p = tmp_path / "m.pyc"
    p.write_bytes(importlib.util.MAGIC_NUMBER + bytes(12) + marshal.dumps(code))
    (tmp_path / "m.py").write_text(src)
    assert pyc.verify(here, [(p, tmp_path / "m.py")])[(tmp_path / "m.py").resolve()] == (
        "OK", "identical 1")


def _decompiler(mapping: dict[str, str]) -> Callable[[Path, tuple[int, int]], str | None]:
    def decompile(path: Path, version: tuple[int, int]) -> str | None:
        return mapping.get(path.name)
    return decompile


def test_decompile_all(here: pyc.Interpreter, tmp_path: Path) -> None:
    files = [(name, _pyc(ORIGINAL, tmp_path / "in" / name))
             for name in ("good.pyc", "nop.pyc", "wrong.pyc", "none.pyc")]
    first = pyc.Backend("first", lambda v: True, function=_decompiler(
        {"good.pyc": ORIGINAL, "nop.pyc": DECOMPILED, "wrong.pyc": WRONG}))
    second = pyc.Backend("second", lambda v: True, function=_decompiler(
        {"wrong.pyc": ORIGINAL}))
    out = {o.rel: o for o in pyc.decompile_all(files, {here.version: here}, [first],
                                                tmp_path / "work")}
    assert (out["good.pyc"].verdict, out["good.pyc"].backend) == ("identical", "first")
    assert out["nop.pyc"].verdict == "equivalent"
    assert out["wrong.pyc"].verdict == "differs" and out["wrong.pyc"].source == WRONG
    assert out["none.pyc"].verdict == "failed"  # the backend had nothing to say
    # the next backend only gets what is left, and wins where it verifies
    out = {o.rel: o for o in pyc.decompile_all(files, {here.version: here}, [first, second],
                                                tmp_path / "work2")}
    assert (out["wrong.pyc"].verdict, out["wrong.pyc"].backend) == ("identical", "second")


PLUGIN = '''
SOURCES = %r

def decompile(path, version):
    return SOURCES.get(path.name)

def register(reg):
    reg.add_pyc_decompiler(decompile)
'''


def test_convert(make_game: Callable[..., Path], tmp_path: Path) -> None:
    root = make_game("Pyc-pc", version="8.3.7")
    _pyc(ORIGINAL, root / "game" / "mylib" / "__init__.pyc")
    _pyc(ORIGINAL, root / "game" / "mylib" / "hard.pyc")
    plugin = tmp_path / "dec_plugin.py"
    plugin.write_text(PLUGIN % {"__init__.pyc": DECOMPILED, "hard.pyc": WRONG})
    plugins.load([str(plugin)], entry_points=False)
    out = tmp_path / "proj"
    res = convert(open_game(root), ConvertOptions(out, jobs=2,
                                                  pyc_python=Path(sys.executable)))
    codes = {d.code: d for d in res.diagnostics}
    assert {"PYC001", "PYC010", "PRJ020"} <= set(codes)
    assert "1 of 2" in codes["PYC001"].message and "1 equivalent" in codes["PYC001"].message
    game = out / "game"
    assert (game / "mylib" / "__init__.py").read_text() == DECOMPILED
    assert not (game / "mylib" / "__init__.pyc").exists()
    assert (game / "mylib" / "hard.pyc").exists()  # still bytecode, and imported by the shim
    assert "mylib/hard.pyc" in codes["PRJ020"].message and (game / SHIM_PATH).exists()
    manifest = json.loads((out / ".rpa2src" / "manifest.json").read_text("utf-8"))
    files = {f["path"]: f for f in manifest["files"]}
    rec = files["game/mylib/__init__.py"]
    assert (rec["kind"], rec["verdict"], rec["decompiler"]) == (
        "decompiled-python", "equivalent", "dec_plugin")
    hard = files["game/mylib/hard.pyc"]["pyc"]
    assert hard["verdict"] == "differs" and hard["attempt"] == ".rpa2src/pyc/mylib/hard.py"
    assert (out / hard["attempt"]).read_text() == WRONG
    assert "Python modules decompiled (verified) | 1" in (
        out / ".rpa2src" / "report.md").read_text("utf-8")

    # --pyc keep, or nothing to decompile with: the bytecode stays
    res = convert(open_game(root), ConvertOptions(tmp_path / "keep", pyc="keep"))
    assert not {"PYC001", "PYC010", "PYC020"} & {d.code for d in res.diagnostics}
    plugins.load((), entry_points=False)
    res = convert(open_game(root), ConvertOptions(tmp_path / "none", pyc_python=Path(
        sys.executable)))
    if not any(b.supports(sys.version_info[:2]) for b in pyc.backends(None)):
        assert "PYC020" in {d.code for d in res.diagnostics}


def test_no_interpreter(make_game: Callable[..., Path], tmp_path: Path) -> None:
    root = make_game("NoPy-pc", version="8.3.7")
    (root / "game" / "old.pyc").write_bytes(b"\x03\xf3\r\n" + bytes(4) + b"c")  # Python 2.7
    backend = pyc.Backend("x", lambda v: True, function=lambda p, v: "")
    plugins.registry().pyc_decompilers.append(("x", backend.function))  # type: ignore[arg-type]
    res = convert(open_game(root), ConvertOptions(tmp_path / "p", pyc_python=Path(
        sys.executable)))
    assert "PYC021" in {d.code for d in res.diagnostics}


# -- uncompyle6 on real Python 2.7 bytecode (opt-in: needs an SDK with Python 2.7) --------


def _real_py2_sdks() -> list[Path]:
    value = os.environ.get("RPA2SRC_TEST_SDK", "")
    roots = [Path(p) for p in value.split(os.pathsep) if p and (Path(p) / "renpy.py").exists()]
    return [r for r in roots if (i := pyc.sdk_interpreter(r)) and i.version == (2, 7)]


PY2_SOURCE = '''\
from __future__ import unicode_literals, print_function


def describe(name, count=1):
    """Text about it."""
    if count == 1:
        return "one " + name
    return "%d %ss" % (count, name)


class Bag(object):
    label = "bag \\u2014 \\"quoted\\""

    def __init__(self):
        self.items = {}

    def add(self, item):
        self.items[item] = self.items.get(item, 0) + 1
'''


@pytest.mark.skipif(pyc.uncompyle6_backend() is None, reason="uncompyle6 is not installed")
@pytest.mark.skipif(not _real_py2_sdks(), reason="set RPA2SRC_TEST_SDK to an SDK with Python 2.7")
@pytest.mark.parametrize("sdk", _real_py2_sdks(), ids=lambda p: p.name)
def test_uncompyle6_python27(sdk: Path, tmp_path: Path) -> None:
    interp = pyc.sdk_interpreter(sdk)
    assert interp is not None
    src = tmp_path / "bag.py"
    src.write_text(PY2_SOURCE, "utf-8")
    make = ("import imp, marshal, sys\n"
            "code = compile(open(sys.argv[1], 'rb').read(), 'bag.py', 'exec')\n"
            "open(sys.argv[2], 'wb').write(imp.get_magic() + b'\\0' * 4 "
            "+ marshal.dumps(code))\n")
    target = tmp_path / "in" / "bag.pyc"
    target.parent.mkdir()
    proc = interp.run(["-c", make, str(src), str(target)], timeout=120)
    assert proc.returncode == 0, proc.stderr
    u6 = pyc.uncompyle6_backend()
    assert u6 is not None
    (out,) = pyc.decompile_all([("bag.pyc", target)], {(2, 7): interp}, [u6],
                               tmp_path / "work")
    assert out.verdict in ("identical", "equivalent"), (out.detail, out.source)
    assert "bu'" not in (out.source or "")


def test_runner_drops_module_return() -> None:
    from rpa2src.pyc.uncompyle6_runner import _drop_module_return

    assert _drop_module_return("x = 1\n\nreturn\n") == "x = 1\n"
    assert _drop_module_return("def f():\n    return\n") == "def f():\n    return\n"


def test_runner_reports_errors(tmp_path: Path) -> None:
    if pyc.uncompyle6_backend() is None:
        pytest.skip("uncompyle6 is not installed")
    bad = tmp_path / "bad.pyc"
    bad.write_bytes(b"\x03\xf3\r\n" + bytes(4) + b"garbage")
    proc = subprocess.run([sys.executable, "-m", "rpa2src.pyc.uncompyle6_runner", str(bad)],
                          capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode != 0


# -- depyo (Python 3) ----------------------------------------------------------------------

needs_depyo = pytest.mark.skipif(pyc.depyo_backend() is None, reason="depyo is not installed")


@needs_depyo
def test_depyo_running_python(here: pyc.Interpreter, tmp_path: Path) -> None:
    """depyo decompiles this Python's own bytecode, and the result is checked."""
    source = ("import os\n\n\ndef f(x, y=2):\n    if x:\n        return y\n"
              "    return os.sep * x\n")
    files = [("m.pyc", _pyc(source, tmp_path / "in" / "m.pyc"))]
    backend = pyc.depyo_backend()
    assert backend is not None
    (out,) = pyc.decompile_all(files, {here.version: here}, [backend], tmp_path / "work")
    assert out.verdict in ("identical", "equivalent"), (out.detail, out.source)


@needs_depyo
@pytest.mark.parametrize("data", [b"garbage", importlib.util.MAGIC_NUMBER + bytes(12) + b"c"])
def test_depyo_runner_fails_cleanly(tmp_path: Path, data: bytes) -> None:
    """A file depyo cannot read: an error and an exit, no hang, nothing written."""
    bad = tmp_path / "in" / "bad.pyc"
    bad.parent.mkdir()
    bad.write_bytes(data)
    proc = subprocess.run([sys.executable, "-P", "-m", "rpa2src.pyc.depyo_runner", str(bad)],
                          capture_output=True, timeout=60, check=False, cwd=tmp_path)
    assert proc.returncode != 0 and not proc.stdout
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["bad.pyc", "in"]


def test_batch_backend(here: pyc.Interpreter, tmp_path: Path) -> None:
    """A batch decompiler is called once, with only what the others left."""
    files = [(name, _pyc(ORIGINAL, tmp_path / "in" / name))
             for name in ("good.pyc", "left.pyc", "lost.pyc")]
    first = pyc.Backend("first", lambda v: True, function=_decompiler(
        {"good.pyc": ORIGINAL}))
    calls: list[list[str]] = []

    def batch(items: list[tuple[Path, tuple[int, int]]]) -> dict[Path, str]:
        calls.append([p.name for p, _ in items])
        return {p: ORIGINAL for p, _ in items if p.name == "left.pyc"}

    last = pyc.Backend("last", lambda v: True, batch=batch)
    out = {o.rel: o for o in pyc.decompile_all(files, {here.version: here}, [first, last],
                                                tmp_path / "work")}
    assert calls == [["left.pyc", "lost.pyc"]]
    assert (out["left.pyc"].verdict, out["left.pyc"].backend) == ("identical", "last")
    assert out["lost.pyc"].verdict == "failed"

    def broken(items: list[tuple[Path, tuple[int, int]]]) -> dict[Path, str]:
        raise RuntimeError("no model")

    out = {o.rel: o for o in pyc.decompile_all(
        files, {here.version: here}, [pyc.Backend("b", lambda v: True, batch=broken)],
        tmp_path / "work2")}
    assert out["left.pyc"].detail == "RuntimeError: no model"


FAKE_PYLINGUAL = '''
import sys
from pathlib import Path
args = sys.argv[1:]
out, src = Path(args[args.index("-o") + 1]), Path(args[-1])
out.mkdir(parents=True, exist_ok=True)
(Path.cwd() / "args.txt").write_text(" ".join(args))
for p in sorted(src.glob("*.pyc")):
    if p.read_bytes().endswith(b"FAIL"):
        continue
    (out / ("decompiled_" + p.stem + ".py")).write_text(%r)
'''


def test_pylingual_plugin(here: pyc.Interpreter, tmp_path: Path,
                          monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "fake_pylingual.py"
    fake.write_text(FAKE_PYLINGUAL % DECOMPILED)
    monkeypatch.setenv("RPA2SRC_PYLINGUAL", f"{sys.executable} -S {fake}")
    monkeypatch.setenv("RPA2SRC_PYLINGUAL_TIMEOUT", "7")
    loaded = plugins.load(["rpa2src.contrib.pylingual"], entry_points=False)
    assert [(p.name, p.origin) for p in loaded] == [
        ("pylingual", "module rpa2src.contrib.pylingual")]
    assert [b.name for b in pyc.backends(None)][-1] == "pylingual"

    a = _pyc(ORIGINAL, tmp_path / "in" / "a.pyc")
    b = tmp_path / "in" / "b.pyc"
    b.write_bytes(a.read_bytes() + b"FAIL")
    from rpa2src.contrib import pylingual

    monkeypatch.setattr(pylingual, "SUPPORTED", ((3, 6), sys.version_info[:2]))
    got = pylingual.decompile([(a, here.version), (b, here.version), (a, (2, 7))])
    assert got == {a: DECOMPILED}
    out = pyc.decompile_all([("a.pyc", a)], {here.version: here},
                            [pyc.Backend("pylingual", lambda v: True,
                                         batch=pylingual.decompile)], tmp_path / "work")
    assert out[0].verdict == "equivalent"


def test_pylingual_plugin_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA2SRC_PYLINGUAL", "no-such-pylingual-here")
    with pytest.raises(plugins.PluginError, match="PyLingual not found"):
        plugins.load(["rpa2src.contrib.pylingual"], entry_points=False)


def test_verify_timeout_and_missing_interpreter(tmp_path: Path) -> None:
    compiled = _pyc(ORIGINAL, tmp_path / "mod.pyc")
    py = tmp_path / "mod.py"
    py.write_text(ORIGINAL)
    slow = tmp_path / "slow.py"
    slow.write_text("import time\ntime.sleep(30)\n")

    class Slow(pyc.Interpreter):
        def run(self, args, *, timeout, cwd=None):  # type: ignore[no-untyped-def,override]
            return super().run([str(slow)], timeout=timeout, cwd=cwd)

    got = pyc.verify(Slow(Path(sys.executable), sys.version_info[:2], "slow"),
                     [(compiled, py)], timeout=1)
    assert got[py.resolve()] == ("ERROR", "the check timed out after 1s")
    gone = pyc.Interpreter(tmp_path / "no-python", sys.version_info[:2], "gone")
    status, detail = pyc.verify(gone, [(compiled, py)])[py.resolve()]
    assert status == "ERROR" and detail.startswith("gone did not run")
