"""zlib decompression with an output-size limit (zip-bomb protection)."""

from __future__ import annotations

import zlib

from rpa2src.errors import FormatError, LimitExceeded

DEFAULT_LIMIT = 512 * 1024 * 1024  # 512 MiB of decompressed data


def decompress(data: bytes, limit: int = DEFAULT_LIMIT) -> bytes:
    """Decompress a complete zlib stream, refusing to produce more than ``limit`` bytes."""
    d = zlib.decompressobj()
    try:
        out = d.decompress(data, limit + 1)
    except zlib.error as e:
        raise FormatError(f"invalid zlib data: {e}") from e
    if len(out) > limit or d.unconsumed_tail:
        raise LimitExceeded(f"decompressed data exceeds limit of {limit} bytes")
    if not d.eof:
        raise FormatError("truncated zlib data")
    return out
