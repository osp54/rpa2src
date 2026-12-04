"""Run depyo on one .pyc and print the source: ``python -m rpa2src.pyc.depyo_runner``.

depyo (MIT, pure Python) reads bytecode of every CPython from 1.0 to 3.15. It is used
as a library, not through its command line: on a file it cannot read, the command line
writes a copy of the input to a path taken from the code object's ``co_filename`` -
which a game's file controls - even with ``--out``. Here nothing is written but stdout.

Each file runs in its own process: depyo patches methods into the built-in ``list``
type when it is imported (``forbiddenfruit``), and a decompiler that hangs or blows the
stack only loses that file. The source is checked against the bytecode afterwards.

The process ends with ``os._exit``: depyo's ``list.pop`` does not raise ``IndexError``
on an empty list, so the standard library's clean-up at exit (weakref sets) loops forever.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main(path: str) -> int:
    sys.setrecursionlimit(20000)
    from depyo.pyc_decompiler import PycDecompiler
    from depyo.pyc_reader import PycReader

    try:
        code = PycReader(Path(path).read_bytes()).ReadObject()
        if code is None:
            raise ValueError("no code object in the file")
        text = str(PycDecompiler(code).decompile().codeFragment())
    except Exception as e:
        sys.stderr.write(f"{type(e).__name__}: {e}\n")
        return 1
    if not text.endswith("\n"):
        text += "\n"
    sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


def _run(path: str) -> None:
    try:
        status = main(path)
    except BaseException:  # anything at all, then leave without clean-up
        status = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)


if __name__ == "__main__":
    _run(sys.argv[1])
