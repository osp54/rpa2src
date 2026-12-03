# Copyright (c) 2021-2024 CensoredUsername
# Copyright (c) 2026 rpa2src contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""``--try-harder`` strategies against obfuscated ``.rpyc`` files.

Port of unrpyc ``deobfuscate.py``. There are two steps: an *extractor* slices the slot
data out of the container (``(data, slot) -> bytes``, raising ``ValueError`` on failure),
then zero or more *decryptors* strip layers such as zlib, base64, hex or string-escape
(``(data, Counter) -> bytes | None``). A candidate is accepted only if it unpickles, via the
safe unpickler, into ``(dict, list)``.

Changes from upstream: no file objects or printing, every decompression is size-limited,
the zlib scan is bounded, and an :class:`~rpa2src.errors.UnsafePickleError` from a
candidate is never swallowed.
"""

from __future__ import annotations

import base64
import binascii
import struct
import zlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from rpa2src.errors import FormatError, LimitExceeded, UnsafePickleError
from rpa2src.formats import zlibsafe
from rpa2src.formats.safepickle import SafeLoadResult, safe_loads

Extractor = Callable[[bytes, int, int], bytes]
Decryptor = Callable[[bytes, Counter, int], "bytes | None"]

# Extractors are simple functions of (data, slotno, limit) -> bytes
# They raise ValueError if they fail
EXTRACTORS: list[Extractor] = []
# Decryptors are simple functions of (bytes, Counter, limit) -> bytes
# They return None if they fail. If they return their input they're also considered to have
# failed.
DECRYPTORS: list[Decryptor] = []

#: zlib scan gives up after this many candidate stream starts
MAX_ZLIB_CANDIDATES = 4096
#: maximum number of decryption layers
MAX_LAYERS = 10


def extractor(f: Extractor) -> Extractor:
    EXTRACTORS.append(f)
    return f


def decryptor(f: Decryptor) -> Decryptor:
    DECRYPTORS.append(f)
    return f


def _decompress(data: bytes, limit: int) -> bytes:
    try:
        return zlibsafe.decompress(data, limit)
    except LimitExceeded:
        raise
    except FormatError as e:
        raise ValueError(str(e)) from None


def _read_slot_table(data: bytes, position: int, slot: int) -> bytes:
    slots = {}
    while position + 12 <= len(data):
        slotid, start, length = struct.unpack("<III", data[position:position + 12])
        if (slotid, start, length) == (0, 0, 0):
            break

        if start + length >= len(data):
            raise ValueError("Broken slot entry")

        slots[slotid] = (start, length)
        position += 12
    else:
        raise ValueError("Broken slot header structure")

    if slot not in slots:
        raise ValueError("Unknown slot id")

    start, length = slots[slot]
    return data[start:start + length]


@extractor
def extract_slot_rpyc(data: bytes, slot: int, limit: int) -> bytes:
    """
    Slot extractor for a file that's in the actual rpyc format
    """
    if data[:10] != b'RENPY RPC2':
        raise ValueError("Incorrect Header")
    return _read_slot_table(data, 10, slot)


@extractor
def extract_slot_legacy(data: bytes, slot: int, limit: int) -> bytes:
    """
    Slot extractor for the legacy format
    """
    if slot != 1:
        raise ValueError("Legacy format only supports 1 slot")
    try:
        return _decompress(data, limit)
    except ValueError:
        raise ValueError("Legacy format did not contain a zlib blob") from None


@extractor
def extract_slot_headerscan(data: bytes, slot: int, limit: int) -> bytes:
    """
    Slot extractor for things that changed the magic and so moved the header around.
    """
    position = 0
    unpack = struct.Struct("<IIIIIIIII").unpack_from
    while position + 36 < len(data):
        a, b, c, d, e, _f, g, _h, _i = unpack(data, position)
        if a == 1 and d == 2 and g == 0 and b + c == e:
            break
        position += 1

    else:
        raise ValueError("Couldn't find a header")

    return _read_slot_table(data, position, slot)


@extractor
def extract_slot_zlibscan(data: bytes, slot: int, limit: int) -> bytes:
    """
    Slot extractor for things that messed with the header structure to the point where it's
    easier to just not bother with it and instead we just look for valid zlib chunks directly.
    """
    chunks = []
    candidates = 0
    position = data.find(b"\x78")
    while position != -1 and position + 1 < len(data):
        if (data[position] * 256 + data[position + 1]) % 31 == 0:
            candidates += 1
            if candidates > MAX_ZLIB_CANDIDATES:
                break
            d = zlib.decompressobj()
            try:
                chunk = d.decompress(data[position:], limit + 1)
            except zlib.error:
                chunk = None
            if chunk is not None and d.eof and len(chunk) <= limit:
                chunks.append(chunk)
                if len(chunks) >= slot:
                    return chunks[slot - 1]
        position = data.find(b"\x78", position + 1)

    raise ValueError("Zlibscan did not find enough chunks")


@decryptor
def decrypt_zlib(data: bytes, count: Counter, limit: int) -> bytes | None:
    try:
        return _decompress(data, limit)
    except ValueError:
        return None


_HEX = frozenset(b"abcdefABCDEF0123456789")
_B64 = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+/=\n")


@decryptor
def decrypt_hex(data: bytes, count: Counter, limit: int) -> bytes | None:
    if not all(i in _HEX for i in count):
        return None
    try:
        return bytes.fromhex(data.decode("ascii"))
    except ValueError:
        return None


@decryptor
def decrypt_base64(data: bytes, count: Counter, limit: int) -> bytes | None:
    if not all(i in _B64 for i in count):
        return None
    try:
        return base64.b64decode(data)
    except (binascii.Error, ValueError):
        return None


@decryptor
def decrypt_string_escape(data: bytes, count: Counter, limit: int) -> bytes | None:
    if not all(0x20 <= i < 0x80 for i in count):
        return None
    try:
        newdata = data.decode("unicode-escape").encode('latin1')
    except (UnicodeError, ValueError):
        return None
    if newdata == data:
        return None
    return newdata


@dataclass
class DeobfResult:
    loaded: SafeLoadResult
    notes: list[str] = field(default_factory=list)


def _try_load(data: bytes, permissive: bool) -> SafeLoadResult | None:
    try:
        result = safe_loads(data, permissive=permissive)
    except UnsafePickleError:
        raise
    except FormatError:
        return None
    value = result.value
    if (isinstance(value, tuple) and len(value) == 2
            and isinstance(value[0], dict) and isinstance(value[1], list)):
        return result
    return None


def try_decrypt_section(raw_data: bytes, *, permissive: bool, limit: int) -> DeobfResult:
    notes: list[str] = []

    layers = 0
    while layers < MAX_LAYERS:
        # can we load it yet?
        loaded = _try_load(raw_data, permissive)
        if loaded is not None:
            return DeobfResult(loaded, notes)

        layers += 1
        count = Counter(raw_data)

        for decrypt in DECRYPTORS:
            newdata = decrypt(raw_data, count, limit)
            if newdata is None or newdata == raw_data:
                continue
            raw_data = newdata
            notes.append(f'performed a round of {decrypt.__name__}')
            break
        else:
            break

    notes.append("Did not know how to decrypt data.")
    raise ValueError("\n".join(notes))


def read_ast(data: bytes, *, permissive: bool = False,
             limit: int = zlibsafe.DEFAULT_LIMIT) -> DeobfResult:
    """Try every extractor/decryptor combination on slot 1 of ``data``.

    Raises :class:`FormatError` (RPYC040) when no strategy works.
    """
    diagnosis = []
    raw_datas: list[bytes] = []

    for extract in EXTRACTORS:
        try:
            raw = extract(data, 1, limit)
        except ValueError as e:
            diagnosis.append(f'strategy {extract.__name__} failed: {e}')
        else:
            diagnosis.append(f'strategy {extract.__name__} success')
            if raw not in raw_datas:
                raw_datas.append(raw)

    if not raw_datas:
        diagnosis.append("All strategies failed. Unable to extract data")
        raise FormatError("; ".join(diagnosis), code="RPYC040")

    for raw_data in raw_datas:
        try:
            result = try_decrypt_section(raw_data, permissive=permissive, limit=limit)
        except ValueError as e:
            diagnosis.append(str(e).replace("\n", "; "))
        else:
            result.notes[:0] = diagnosis
            return result

    diagnosis.append("All strategies failed. Unable to deobfuscate data")
    raise FormatError("; ".join(diagnosis), code="RPYC040")


__all__ = ["DECRYPTORS", "EXTRACTORS", "DeobfResult", "read_ast"]
