"""Archives with non-standard headers (deobf.archive)."""

from __future__ import annotations

import io
import pickle
import zlib
from collections.abc import Callable
from pathlib import Path

import pytest

from rpa2src.api import open_game
from rpa2src.deobf import archive
from rpa2src.errors import FormatError
from rpa2src.vfs.overlay import mount

PNG = b"\x89PNG\r\n\x1a\n"
FILES = {
    "images/bg.png": PNG + b"background" * 20,
    "audio/theme.ogg": b"OggS" + b"\1" * 300,
    "script.rpyc": b"RENPY RPC2" + b"\2" * 100,
    "data/notes.txt": b"plain text",
    "gui/frame.png": PNG + b"frame" * 7,
}

Header = Callable[[int, int], bytes]


def build(header: Header, key: int, header_len: int, files: dict[str, bytes] = FILES,
          padding: bytes = b"Made with Ren'Py.") -> bytes:
    """Ren'Py's layout with any header: header, padding, files, zlib(pickle(index))."""
    body = bytearray(padding)
    index = {}
    for name in sorted(files):
        index[name] = [((header_len + len(body)) ^ key, len(files[name]) ^ key)]
        body += files[name]
    offset = header_len + len(body)
    head = header(offset, key)
    assert len(head) == header_len, (len(head), header_len)
    return head + bytes(body) + zlib.compress(pickle.dumps(index, 2))


def contents(data: bytes) -> dict[str, bytes]:
    idx = archive.read_index(io.BytesIO(data), len(data))
    out = {}
    for name, segs in idx.entries.items():
        out[name] = b"".join(s.prefix[:s.size] + data[s.offset:s.offset + s.data_length]
                               for s in segs)
    return out


VARIANTS: dict[str, tuple[Header, int]] = {
    # key in the third field, a decoy in the second
    "RPA-3.2": (lambda off, k: b"RPA-3.2 %016x %08x %08x\n" % (off, 0x1234ABCD, k), 43),
    "RPA-4.0": (lambda off, k: b"RPA-4.0 %016x %08x\n" % (off, k), 34),
    # key stored scrambled with a constant: only the data tells it
    "ALT-1.0": (lambda off, k: b"ALT-1.0 %08x %016x\n" % (k ^ 0xDABE8DF0, off), 34),
    # key split into two fields
    "XYZ-9": (lambda off, k: b"XYZ-9 %08x %08x %08x\n" % (off, k ^ 0x0F0F0F0F, 0x0F0F0F0F), 33),
}


@pytest.mark.parametrize("variant", sorted(VARIANTS))
@pytest.mark.parametrize("key", [0x42424242, 0x10, 0])
def test_variants(variant: str, key: int) -> None:
    header, length = VARIANTS[variant]
    data = build(header, key, length)
    assert contents(data) == FILES
    idx = archive.read_index(io.BytesIO(data), len(data))
    assert idx.version == variant
    assert idx.note and f"key {key:#x}" in idx.note


def test_no_padding_and_many_files() -> None:
    files = {f"images/{i:04}.png": PNG + bytes([i % 256]) * (i % 50) for i in range(500)}
    header, length = VARIANTS["ALT-1.0"]
    data = build(header, 0x5EED, length, files, padding=b"")
    assert contents(data) == files


def test_unreadable_index() -> None:
    data = b"ZiX-12A 0000000000000030 deadbeef\n" + b"\0" * 64
    with pytest.raises(FormatError) as exc:
        archive.read_index(io.BytesIO(data), len(data))
    assert exc.value.code == "ARC010"


def test_mount(tmp_path: Path) -> None:
    game = tmp_path / "G" / "game"
    game.mkdir(parents=True)
    header, length = VARIANTS["RPA-3.2"]
    (game / "a.rpa").write_bytes(build(header, 0x77, length))
    header, length = VARIANTS["ALT-1.0"]
    (game / "b.rpa").write_bytes(build(header, 0x99, length, {"extra.png": PNG + b"x"}))

    vfs = mount(game)
    assert {d.code for d in vfs.diagnostics} == {"ARC011", "ARC010"}
    assert vfs.get("images/bg.png") is not None and vfs.get("extra.png") is None

    vfs = mount(game, try_harder=True)
    assert sorted(d.code for d in vfs.diagnostics) == ["ARC011", "ARC012"]
    with vfs.open("extra.png") as f:
        assert f.read() == PNG + b"x"
    with vfs.open("audio/theme.ogg") as f:
        assert f.read() == FILES["audio/theme.ogg"]
    assert open_game(tmp_path / "G", try_harder=True).vfs.get("extra.png") is not None
