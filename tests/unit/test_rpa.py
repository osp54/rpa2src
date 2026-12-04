from __future__ import annotations

import io
import pickle
import zlib

import pytest

from rpa2src.errors import FormatError, LimitExceeded, UnsafePickleError
from rpa2src.formats import rpa, zlibsafe


@pytest.mark.parametrize("version", [rpa.RPA2, rpa.RPA3])
def test_roundtrip(version: str) -> None:
    files = {"a.txt": b"hello", "dir/b.bin": bytes(range(256)), "ünï.png": b"x"}
    data = rpa.write_archive(files, version=version)
    idx = rpa.read_index(io.BytesIO(data), len(data))
    assert idx.version == version
    assert set(idx.entries) == set(files)
    for name, content in files.items():
        (seg,) = idx.entries[name]
        assert data[seg.offset : seg.offset + seg.length] == content


def test_detect() -> None:
    assert rpa.detect(b"RPA-3.0 0000") == rpa.RPA3
    assert rpa.detect(b"RPA-2.0 0000") == rpa.RPA2
    assert rpa.detect(b"ZiX-12A") is None


def _archive_with_index(index_pickle: bytes) -> bytes:
    body = b"RPA-3.0 " + b"%016x" % 34 + b" 00000000\n"
    return body + zlib.compress(index_pickle)


def test_index_with_global_is_refused() -> None:
    class Evil:
        def __reduce__(self):  # type: ignore[no-untyped-def]
            import os
            return (os.system, ("echo pwned",))

    data = _archive_with_index(pickle.dumps({"x": Evil()}, 2))
    with pytest.raises(UnsafePickleError):
        rpa.read_index(io.BytesIO(data), len(data))


def test_entry_outside_file_is_rejected() -> None:
    data = _archive_with_index(pickle.dumps({"x": [(10, 10**9)]}, 2))
    with pytest.raises(FormatError):
        rpa.read_index(io.BytesIO(data), len(data))


def test_py2_style_bytes_names_and_prefix() -> None:
    idx = rpa.read_rpi(zlib.compress(pickle.dumps({b"caf\xc3\xa9.txt": [(0, 1, "p")],
                                                   b"\xff.bin": [(1, 1)]}, 2)))
    assert idx.entries["café.txt"][0].prefix == b"p"
    assert "\xff.bin" in idx.entries and idx.lossy_names == ["\xff.bin"]


def test_garbage_index() -> None:
    data = b"RPA-3.0 " + b"%016x" % 34 + b" 00000000\n" + b"not zlib at all"
    with pytest.raises(FormatError):
        rpa.read_index(io.BytesIO(data), len(data))


def test_zlib_limit() -> None:
    bomb = zlib.compress(b"\0" * 10_000)
    with pytest.raises(LimitExceeded):
        zlibsafe.decompress(bomb, limit=100)
    assert zlibsafe.decompress(bomb, limit=10_000) == b"\0" * 10_000


def test_renpy8_pyexpr_keeps_its_column() -> None:
    from rpa2src.formats import safepickle

    cls = safepickle._PyExprNew
    expr = cls("a + 1", "script.rpy", 12, 3, 0xBEEF, 8)
    assert (str(expr), expr.linenumber, expr.py, expr.hashcode, expr.column) == (
        "a + 1", 12, 3, 0xBEEF, 8)
    assert cls("x", "f", 1).column is None
