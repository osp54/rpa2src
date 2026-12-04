"""Archives with a non-standard header (DESIGN §5.6, FORMATS.md §1 "Unofficial variants").

Modified engines keep the RPA layout (data, then a zlib-compressed pickled index whose
offsets and lengths are XORed with a key) but change the header line: another magic
(``RPA-3.2``, ``RPA-4.0``, ``ALT-1.0``, …), extra fields, a key stored scrambled. Instead of
hard-coding each variant, this strategy works from what every such archive must satisfy:

1. the index offset is one of the hex fields of the first line, and a zlib stream that
   unpickles into ``{name: [(offset, length[, prefix]), ...]}`` starts there;
2. the key turns every segment into a range inside the data area. Candidates come from
   the header fields (each, XOR combinations) and from the data itself: the first file
   starts right after the header line, so ``key = raw_offset ^ start`` for some entry and
   a small padding;
3. among keys that pass (2), the best is the one under which files of known types start
   with their signatures and segments do not overlap.

Nothing is executed and the result is validated before it is used.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from itertools import pairwise
from typing import Any, BinaryIO

from rpa2src.errors import FormatError, LimitExceeded, UnsafePickleError
from rpa2src.formats import rpa
from rpa2src.kinds import SIGNATURES

MAX_TOKENS = 8
MAX_PADDING = 64
SAMPLE = 64
_SIGS = {**SIGNATURES, "rpyc": (b"RENPY RPC2", b"RENPY RPC"), "rpymc": (b"RENPY RPC2",)}
_TOKEN = re.compile(rb"^[0-9a-fA-F]{1,16}$")


def header_line(head: bytes) -> tuple[str, list[int], int]:
    """(magic, hex fields, length of the line including the newline)."""
    line, nl, _ = head.partition(b"\n")
    parts = line.split()
    if not parts or not nl:
        raise FormatError("archive has no header line", code="ARC010")
    magic = parts[0].decode("ascii", "replace")
    tokens = [int(p, 16) for p in parts[1:] if _TOKEN.match(p)][:MAX_TOKENS]
    return magic, tokens, len(line) + 1


def _raw_segments(raw: Mapping[Any, Any]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for segs in raw.values():
        if not isinstance(segs, list | tuple):
            raise FormatError("archive entry has malformed segments", code="ARC003")
        for seg in segs:
            if (not isinstance(seg, list | tuple) or len(seg) not in (2, 3)
                    or not all(isinstance(v, int) and not isinstance(v, bool) for v in seg[:2])):
                raise FormatError("archive entry has a malformed segment", code="ARC003")
            out.append((seg[0], seg[1]))
    return out


def _fits(segs: Iterable[tuple[int, int]], key: int, start: int, end: int) -> bool:
    for o, n in segs:
        o ^= key
        n ^= key
        if o < start or n < 0 or o + n > end:
            return False
    return True


def _key_candidates(tokens: list[int], offset: int, segs: list[tuple[int, int]],
                    data_start: int) -> list[tuple[int, str]]:
    rest = [t for t in tokens if t != offset]
    cands: list[tuple[int, str]] = [(0, "no key")]
    for i, t in enumerate(tokens):
        cands.append((t, f"field {i + 1}"))
    acc = 0
    for t in rest:
        acc ^= t
    cands.append((acc, "XOR of the other fields"))
    for i in range(len(rest)):
        for j in range(i + 1, len(rest)):
            cands.append((rest[i] ^ rest[j], "XOR of two fields"))
    # derived from the data: some entry starts right after the header (plus padding)
    firsts = sorted({o for o, _ in segs})[:16] + [o for o, _ in segs[:16]]
    for o in dict.fromkeys(firsts):
        for pad in range(MAX_PADDING + 1):
            cands.append((o ^ (data_start + pad), "derived from the entries"))
    seen: set[int] = set()
    unique = []
    for k, why in cands:
        if k not in seen and k >= 0:
            seen.add(k)
            unique.append((k, why))
    return unique


def _score(f: BinaryIO, index: rpa.RpaIndex) -> tuple[int, int]:
    """(files whose bytes match their extension, -overlapping segments)."""
    matches = checked = 0
    for name, segs in index.entries.items():
        ext = name.lower().rsplit(".", 1)[-1]
        sigs = _SIGS.get(ext)
        if not sigs or not segs or checked >= SAMPLE:
            continue
        checked += 1
        first = segs[0]
        f.seek(first.offset)
        head = first.prefix + f.read(16)
        matches += any(head.startswith(s) for s in sigs)
    spans = sorted((s.offset, s.offset + s.data_length) for segs in index.entries.values()
                   for s in segs if s.data_length)
    overlaps = sum(1 for a, b in pairwise(spans) if b[0] < a[1])
    return matches, -overlaps


def read_index(f: BinaryIO, size: int) -> rpa.RpaIndex:
    """Read an archive whose header is not one of the official ones."""
    f.seek(0)
    head = f.read(rpa.HEADER_PEEK * 2)
    magic, tokens, data_start = header_line(head)
    problems: list[str] = []
    for offset in dict.fromkeys(tokens):
        if not data_start <= offset < size:
            continue
        f.seek(offset)
        if f.read(1) != b"\x78":
            continue
        f.seek(offset)
        try:
            raw = rpa.load_index_pickle(f.read(size - offset))
            if not isinstance(raw, Mapping):
                raise FormatError("archive index is not a dict", code="ARC003")
            if len(raw) > rpa.MAX_ENTRIES:
                raise LimitExceeded("archive index is too large")
            segs = _raw_segments(raw)
        except (FormatError, UnsafePickleError, LimitExceeded) as e:
            problems.append(f"index at {offset:#x}: {e}")
            continue
        sample = segs[:SAMPLE]
        best: tuple[tuple[int, int], int, str, rpa.RpaIndex] | None = None
        for key, why in _key_candidates(tokens, offset, segs, data_start):
            if not _fits(sample, key, data_start, offset) or not _fits(segs, key, data_start,
                                                                     offset):
                continue
            index = rpa.parse_index(raw, magic, key, offset)
            score = _score(f, index)
            if best is None or score > best[0]:
                best = (score, key, why, index)
        if best is None:
            problems.append(f"index at {offset:#x}: no key puts every entry inside the file")
            continue
        (matches, _), key, why, index = best
        index.note = (f"index at {offset:#x}, key {key:#x} ({why}); "
                      f"{matches} sampled file(s) match their type")
        return index
    detail = "; ".join(problems) if problems else "no header field points to an index"
    raise FormatError(f"unknown archive format {magic!r}: {detail}", code="ARC010",
                      hint="the game reads it with its own code; --inject lets it hand the "
                      "files over")
