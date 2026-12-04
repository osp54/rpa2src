"""RPA archives (see docs/FORMATS.md §1).

RPA-3.0: b"RPA-3.0 " + 16 hex index offset + b" " + 8 hex key + b"\\n";
         index entries are XORed with the key.
RPA-2.0: b"RPA-2.0 " + 16 hex index offset + b"\\n".
RPA-1.0: separate <stem>.rpi file holding zlib(pickle(index)); data in <stem>.rpa.

The index is zlib(pickle(dict)): name -> [(offset, length) | (offset, length, prefix), ...].
It is unpickled with a loader that refuses every global, so it can only produce plain data.
"""

from __future__ import annotations

import io
import pickle
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, BinaryIO

from rpa2src.errors import FormatError, LimitExceeded, UnsafePickleError
from rpa2src.formats import zlibsafe

RPA3 = "RPA-3.0"
RPA2 = "RPA-2.0"
RPA1 = "RPA-1.0"

HEADERS: dict[bytes, str] = {b"RPA-3.0 ": RPA3, b"RPA-2.0 ": RPA2}
HEADER_PEEK = 64

MAX_INDEX_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 2_000_000


@dataclass(frozen=True)
class Segment:
    """A piece of a member: ``prefix`` then bytes from the file at ``offset``.

    As in Ren'Py (``SubFile``), rpatool and unrpa, ``length`` counts the prefix too: the
    file holds ``length - len(prefix)`` bytes of it.
    """

    offset: int
    length: int
    prefix: bytes = b""

    @property
    def size(self) -> int:
        return max(0, self.length)

    @property
    def data_length(self) -> int:
        """How many bytes are read from the file at ``offset``."""
        return max(0, self.length - len(self.prefix))


@dataclass
class RpaIndex:
    version: str
    # name as decoded from the index -> segments
    entries: dict[str, tuple[Segment, ...]] = field(default_factory=dict)
    # names that could not be decoded as UTF-8 and fell back to latin-1
    lossy_names: list[str] = field(default_factory=list)
    # how a non-standard archive was read (deobf.archive), for the diagnostics
    note: str | None = None
    # the plugin that read it, if any
    plugin: str | None = None

    def size_of(self, name: str) -> int:
        return sum(s.size for s in self.entries[name])


def _latin1_encode(text: str, encoding: str = "latin1") -> bytes:
    """Stand-in for _codecs.encode, which protocol-2 pickles from Python 3 use for bytes."""
    if encoding.replace("-", "").lower() not in ("latin1", "iso88591"):
        raise UnsafePickleError(f"archive index uses _codecs.encode with {encoding!r}")
    return text.encode("latin-1")


# The only globals plain data needs: protocol 2 encodes bytes as _codecs.encode(s, "latin1")
# and empty bytes as bytes(). Everything maps to a harmless local constructor.
_SAFE_GLOBALS: dict[tuple[str, str], Any] = {
    ("_codecs", "encode"): _latin1_encode,
    ("builtins", "bytes"): bytes,
    ("__builtin__", "bytes"): bytes,
    ("builtins", "bytearray"): bytearray,
    ("__builtin__", "bytearray"): bytearray,
    ("builtins", "set"): set,
    ("__builtin__", "set"): set,
    ("builtins", "frozenset"): frozenset,
    ("__builtin__", "frozenset"): frozenset,
}


class _DataOnlyUnpickler(pickle.Unpickler):
    """Unpickler that can only build plain data: no arbitrary globals, no persistent ids."""

    def find_class(self, module: str, name: str) -> Any:
        try:
            return _SAFE_GLOBALS[(module, name)]
        except KeyError:
            raise UnsafePickleError(
                f"archive index references a global: {module}.{name}"
            ) from None

    def persistent_load(self, pid: Any) -> Any:
        raise UnsafePickleError("archive index uses persistent ids")


def detect(head: bytes) -> str | None:
    """Return the format version from the first bytes of a .rpa file, or None."""
    for magic, version in HEADERS.items():
        if head.startswith(magic):
            return version
    return None


def _decode_name(raw: Any, lossy: list[str]) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, bytes):
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            name = raw.decode("latin-1")
            lossy.append(name)
            return name
    raise FormatError(f"archive index key has unexpected type {type(raw).__name__}", code="ARC003")


def _as_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FormatError("archive index entry has a non-integer offset or length", code="ARC003")
    return value


def parse_index(
    raw_index: Any, version: str, key: int, archive_size: int | None
) -> RpaIndex:
    if not isinstance(raw_index, Mapping):
        raise FormatError("archive index is not a dict", code="ARC003")
    if len(raw_index) > MAX_ENTRIES:
        raise LimitExceeded(f"archive index has more than {MAX_ENTRIES} entries")

    index = RpaIndex(version)
    for raw_name, raw_segments in raw_index.items():
        name = _decode_name(raw_name, index.lossy_names)
        if not isinstance(raw_segments, list | tuple):
            raise FormatError(f"archive entry {name!r} has malformed segments", code="ARC003")
        segments: list[Segment] = []
        for seg in raw_segments:
            if not isinstance(seg, list | tuple) or len(seg) not in (2, 3):
                raise FormatError(f"archive entry {name!r} has a malformed segment", code="ARC003")
            offset = _as_int(seg[0]) ^ key
            length = _as_int(seg[1]) ^ key
            prefix: bytes = b""
            if len(seg) == 3 and seg[2]:
                p = seg[2]
                if isinstance(p, str):
                    prefix = p.encode("latin-1")
                elif isinstance(p, bytes):
                    prefix = p
                else:
                    raise FormatError(f"archive entry {name!r} has a bad prefix", code="ARC003")
            if offset < 0 or length < 0:
                raise FormatError(f"archive entry {name!r} has a negative offset", code="ARC004")
            if archive_size is not None and offset + max(0, length - len(prefix)) > archive_size:
                raise FormatError(
                    f"archive entry {name!r} points past the end of the archive", code="ARC004"
                )
            segments.append(Segment(offset, length, prefix))
        index.entries[name] = tuple(segments)
    return index


def load_index_pickle(compressed: bytes) -> Any:
    data = zlibsafe.decompress(compressed, MAX_INDEX_BYTES)
    try:
        return _DataOnlyUnpickler(io.BytesIO(data), encoding="bytes").load()
    except UnsafePickleError:
        raise
    except Exception as e:  # pickle raises a zoo of exception types on garbage
        raise FormatError(f"archive index is not a valid pickle: {e}", code="ARC003") from e


def read_index(f: BinaryIO, size: int) -> RpaIndex:
    """Read the index of an RPA-2.0/3.0 archive. ``size`` is the archive file size."""
    f.seek(0)
    head = f.read(HEADER_PEEK)
    version = detect(head)
    if version is None:
        raise FormatError("not a known RPA archive header", code="ARC001")
    line = head.split(b"\n", 1)[0]
    parts = line.split()
    try:
        offset = int(parts[1], 16)
        key = int(parts[2], 16) if version == RPA3 else 0
    except (IndexError, ValueError) as e:
        raise FormatError(f"malformed {version} header", code="ARC002") from e
    if not 0 < offset < size:
        raise FormatError(f"{version} index offset is outside the file", code="ARC002")
    f.seek(offset)
    raw = load_index_pickle(f.read(size - offset))
    return parse_index(raw, version, key, offset)


def read_rpi(data: bytes, archive_size: int | None = None) -> RpaIndex:
    """Read an RPA-1.0 index (.rpi file content)."""
    return parse_index(load_index_pickle(data), RPA1, 0, archive_size)


def write_archive(
    files: Mapping[str, bytes], version: str = RPA3, key: int = 0xDEADBEEF
) -> bytes:
    """Build an archive in memory (tests, future `pack`). Mirrors Ren'Py's writer layout."""
    if version not in (RPA2, RPA3):
        raise ValueError(f"cannot write {version}")
    header_len = 34 if version == RPA3 else 25
    body = bytearray(b"Made with Ren'Py.")
    index: dict[str, list[tuple[int, int]]] = {}
    k = key if version == RPA3 else 0
    for name in sorted(files):
        data = files[name]
        index[name] = [((header_len + len(body)) ^ k, len(data) ^ k)]
        body += data
    offset = header_len + len(body)
    if version == RPA3:
        header = f"RPA-3.0 {offset:016x} {key:08x}\n".encode()
    else:
        header = f"RPA-2.0 {offset:016x}\n".encode()
    assert len(header) == header_len
    return header + bytes(body) + zlib.compress(pickle.dumps(index, 2))
