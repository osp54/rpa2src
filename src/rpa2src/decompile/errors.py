"""Errors raised by the decompiler."""

from __future__ import annotations

from rpa2src.errors import FormatError


class DecompileError(FormatError):
    """A compiled script could not be turned back into source (codes DECxxx)."""

    code = "DEC001"
