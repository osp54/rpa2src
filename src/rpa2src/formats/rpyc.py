"""The .rpyc / .rpymc container (see docs/FORMATS.md §3).

v2: b"RENPY RPC2", then 12-byte entries (uint32 slot, start, length; little-endian)
terminated by slot 0, then zlib-compressed slot data, then a 16-byte MD5 trailer.
v1 (legacy): the whole file is zlib(pickle).
"""

from __future__ import annotations

import struct
from collections.abc import Iterable
from dataclasses import dataclass, field

from rpa2src.errors import FormatError, LimitExceeded
from rpa2src.formats import zlibsafe

RPYC2_HEADER = b"RENPY RPC2"
_ENTRY = struct.Struct("<III")
MAX_SLOTS = 64
MD5_SIZE = 16


@dataclass
class RpycContainer:
    """Raw (still compressed) slot payloads of a compiled script."""

    legacy: bool
    slots: dict[int, bytes] = field(default_factory=dict)
    md5: bytes | None = None

    def pickle_data(self, slot: int, limit: int = zlibsafe.DEFAULT_LIMIT) -> bytes:
        """Decompressed pickle bytes of ``slot``."""
        if slot not in self.slots:
            raise FormatError(f"rpyc slot {slot} not present", code="RPYC020")
        try:
            return zlibsafe.decompress(self.slots[slot], limit)
        except LimitExceeded:
            raise
        except FormatError as e:
            hint = "the game may obfuscate its scripts: try --try-harder, or --inject"
            if self.legacy:
                head = self.slots[slot][:10]
                raise FormatError(f"not a compiled Ren'Py script (header {head!r})",
                                  code="RPYC010", hint=hint) from e
            raise FormatError(f"rpyc slot {slot} is not zlib data ({e})", code="RPYC011",
                              hint=hint) from e

    def first_pickle(
        self, prefer: Iterable[int] = (1, 2), limit: int = zlibsafe.DEFAULT_LIMIT
    ) -> tuple[int, bytes]:
        """Return (slot, pickle bytes) for the first available preferred slot."""
        for slot in prefer:
            if slot in self.slots:
                return slot, self.pickle_data(slot, limit)
        raise FormatError("rpyc has none of the expected slots", code="RPYC020")


def read_container(data: bytes) -> RpycContainer:
    """Parse the container layer of an .rpyc file. Does not unpickle anything."""
    if not data.startswith(RPYC2_HEADER):
        return RpycContainer(legacy=True, slots={1: data})

    slots: dict[int, bytes] = {}
    pos = len(RPYC2_HEADER)
    max_end = len(RPYC2_HEADER)
    for _ in range(MAX_SLOTS):
        if pos + _ENTRY.size > len(data):
            raise FormatError("truncated rpyc slot table", code="RPYC001")
        slot, start, length = _ENTRY.unpack_from(data, pos)
        pos += _ENTRY.size
        if slot == 0:
            break
        if start + length > len(data) or start < pos:
            raise FormatError(f"rpyc slot {slot} points outside the file", code="RPYC002")
        slots[slot] = data[start : start + length]
        max_end = max(max_end, start + length)
    else:
        raise FormatError("rpyc slot table is not terminated", code="RPYC001")

    md5 = data[-MD5_SIZE:] if len(data) - max_end == MD5_SIZE else None
    return RpycContainer(legacy=False, slots=slots, md5=md5)


def write_container(slots: dict[int, bytes], md5: bytes | None = None, level: int = 3) -> bytes:
    """Build an RPC2 container from *uncompressed* slot payloads (used by tests and inject)."""
    import zlib

    count = max(3, len(slots) + 1)
    header_size = len(RPYC2_HEADER) + _ENTRY.size * count
    table = bytearray()
    body = bytearray()
    for slot in sorted(slots):
        comp = zlib.compress(slots[slot], level)
        table += _ENTRY.pack(slot, header_size + len(body), len(comp))
        body += comp
    table += b"\0" * (_ENTRY.size * count - len(table))
    return RPYC2_HEADER + bytes(table) + bytes(body) + (md5 or b"")
