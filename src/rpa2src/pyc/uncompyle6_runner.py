"""Run uncompyle6 on one .pyc and print the source: ``python -m rpa2src.pyc.uncompyle6_runner``.

Each file runs in its own process, so a decompiler that hangs or blows the stack only
loses that file. Some bugs of uncompyle6 3.9 / xdis 6.1 on Python 3 hosts are patched here
(the source is checked against the bytecode afterwards anyway):

- a Python 2 ``unicode`` constant prints as ``u'...'`` without escaping its contents,
  and wrongly for anything that is not ASCII (it now uses ``\\u`` escapes);
- under ``from __future__ import unicode_literals`` it gets a ``b`` in front
  (``bu'...'``), because xdis loads it as a subclass of ``str``;
- a Python 2 ``unicode`` docstring prints as ``b'...'`` inside the quotes (the ``str``
  value of that subclass is the ``repr`` of its bytes);
- the implicit ``return None`` of a Python 2 module comes out as a final ``return``
  (never valid at the top level), so it is dropped.
"""

from __future__ import annotations

import io
import sys
from typing import Any


def _text(value: bytes) -> str:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return value.decode("latin-1")


def _patch() -> None:
    import importlib

    from uncompyle6.semantics import helper
    from uncompyle6.semantics.n_actions import NonterminalActions
    from xdis.cross_types import UnicodeForPython3

    def unicode_repr(self: Any) -> str:
        return "u" + ascii(_text(self.value))  # Python 2 reads source without a coding as ASCII

    print_docstring = helper.print_docstring

    def docstring(self: Any, indent: Any, doc: Any) -> Any:
        if isinstance(doc, UnicodeForPython3):
            doc = _text(doc.value)
        return print_docstring(self, indent, doc)

    for name in ("helper", "make_function1", "make_function2", "make_function3", "n_actions",
                 "pysource"):
        module = importlib.import_module("uncompyle6.semantics." + name)
        if getattr(module, "print_docstring", None) is print_docstring:
            module.print_docstring = docstring  # type: ignore[attr-defined]

    UnicodeForPython3.__repr__ = unicode_repr
    original = NonterminalActions.n_LOAD_CONST

    def n_load_const(self: Any, node: Any) -> Any:
        if self.FUTURE_UNICODE_LITERALS and isinstance(node.pattr, UnicodeForPython3):
            self.write(repr(node.pattr))
            self.prune()
        return original(self, node)

    NonterminalActions.n_LOAD_CONST = n_load_const


def main(path: str) -> int:
    sys.setrecursionlimit(20000)
    _patch()
    from uncompyle6.main import decompile_file

    out = io.StringIO()
    try:
        decompile_file(path, out)
    except Exception as e:
        sys.stderr.write(f"{type(e).__name__}: {e}\n")
        return 1
    text = _drop_module_return(out.getvalue())
    if not text.isascii():  # a docstring: Python 2 needs to be told the source is UTF-8
        text = "# -*- coding: utf-8 -*-\n" + text
    sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


def _drop_module_return(text: str) -> str:
    lines = text.rstrip("\n").split("\n")
    if lines and lines[-1] == "return":
        lines.pop()
    return "\n".join(lines).rstrip("\n") + "\n"


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
