"""Structural comparison of two compiled-script ASTs (DESIGN §5.9).

Both sides are walked with the normalization of ``dump_ast(comparable=True)``: serials,
statement names, file names and column offsets are dropped; fields that differ only by
Ren'Py version noise are skipped. The walk yields ``(path, leaf)`` pairs, so a difference
is reported as a path such as ``stmts[42].block[3].what``.

- ``identical``: equal, line numbers included;
- ``equivalent``: equal once line numbers, layout hashes and analysis caches are
  ignored;
- ``differs``: something else differs; the first difference is reported.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import zip_longest
from typing import Any, Literal

Verdict = Literal["identical", "equivalent", "differs"]

# Attributes that only carry source positions or layout, and caches the engine fills in
# when it analyses screens (old SDKs shipped .rpyc files with SLNode.constant pickled in).
# PyCode.hashcode hashes a python block as it was laid out in the file, before dedenting,
# so it changes with the block's indentation; the code itself is compared via `source`.
_LINE_KEYS = frozenset({"linenumber", "location", "loc", "lineno", "line", "col_offset",
                        "constant", "hashcode"})


@dataclass(frozen=True)
class Comparison:
    verdict: Verdict
    path: str | None = None       # first difference (None unless "differs")
    original: str | None = None   # repr of the original value at ``path``
    recompiled: str | None = None


def _dumper() -> Any:
    from rpa2src.decompiler.astdump import AstDumper

    return AstDumper(None, comparable=True)  # type: ignore[no-untyped-call]


def _short(text: str, limit: int = 120) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _class_name(obj: Any) -> str:
    cls = type(obj)
    return f"{getattr(cls, '__module__', '?')}.{getattr(cls, '__name__', '?')}"


def walk(
    ast: Any, *, ignore_lines: bool = False, root: str = "stmts"
) -> Iterator[tuple[str, str]]:
    """Leaves of ``ast`` as (path, normalized repr), in a deterministic order."""
    from rpa2src.decompiler.astdump import _MISSING
    from rpa2src.decompiler.renpycompat import PYEXPR_TYPES

    pyexpr_types: tuple[type, ...] = tuple(PYEXPR_TYPES)  # type: ignore[arg-type]
    dumper = _dumper()
    seen: set[int] = set()

    def visit(obj: Any, path: str) -> Iterator[tuple[str, str]]:
        if obj is None or isinstance(obj, bool | int | float | bytes | bytearray):
            yield path, repr(obj)
            return
        if isinstance(obj, pyexpr_types):
            yield path, repr(str(obj))
            return
        if isinstance(obj, str):
            yield path, repr(str(obj))
            return
        if inspect.isclass(obj):
            yield path, f"<class {_class_name(obj)}>"
            return
        if id(obj) in seen:
            yield path, "<circular>"
            return
        seen.add(id(obj))
        try:
            if isinstance(obj, list | tuple):
                yield f"{path}#len", str(len(obj))
                for i, item in enumerate(obj):
                    yield from visit(item, f"{path}[{i}]")
            elif isinstance(obj, set | frozenset):
                items = sorted(obj, key=repr)
                yield f"{path}#len", str(len(items))
                for i, item in enumerate(items):
                    yield from visit(item, f"{path}{{{i}}}")
            elif isinstance(obj, dict):
                yield f"{path}#keys", repr(sorted(map(repr, obj)))
                for key in sorted(obj, key=repr):
                    yield from visit(obj[key], f"{path}[{key!r}]")
            else:
                yield f"{path}#class", _class_name(obj)
                for key in dir(obj):
                    if ignore_lines and key in _LINE_KEYS:
                        continue
                    value = dumper.get_value(obj, key)
                    if value is _MISSING:
                        continue
                    yield from visit(value, f"{path}.{key}")
        finally:
            seen.discard(id(obj))

    yield from visit(ast, root)


_END = ("", "<missing>")


def _first_difference(a: Any, b: Any, ignore_lines: bool) -> tuple[str, str, str] | None:
    left = walk(a, ignore_lines=ignore_lines)
    right = walk(b, ignore_lines=ignore_lines)
    for (pa, va), (pb, vb) in zip_longest(left, right, fillvalue=_END):
        if pa != pb or va != vb:
            if pa == pb or not pb:
                path = pa
            elif not pa:
                path = pb
            else:
                path = _common_prefix(pa, pb)
            return _clean(path), va, vb
    return None


def _common_prefix(a: str, b: str) -> str:
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    cut = max(a.rfind(".", 0, i), a.rfind("[", 0, i))
    return a[:cut] if cut > 0 else a[:i]


def _clean(path: str) -> str:
    return path.split("#", 1)[0]


def compare(original: Any, recompiled: Any) -> Comparison:
    """Compare two statement lists (``LoadedScript.stmts``)."""
    if _first_difference(original, recompiled, ignore_lines=False) is None:
        return Comparison("identical")
    diff = _first_difference(original, recompiled, ignore_lines=True)
    if diff is None:
        return Comparison("equivalent")
    path, a, b = diff
    return Comparison("differs", path, _short(a), _short(b))
