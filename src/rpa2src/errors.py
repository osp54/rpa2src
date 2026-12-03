"""Exception hierarchy. Every error raised on bad input derives from Rpa2SrcError."""

from __future__ import annotations


class Rpa2SrcError(Exception):
    """Base class for all errors rpa2src raises on purpose."""

    code: str = "E000"

    def __init__(self, message: str, *, code: str | None = None, hint: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.hint = hint


class FormatError(Rpa2SrcError):
    """Input data does not follow the expected binary format."""


class LimitExceeded(FormatError):
    """Input would exceed a safety limit (decompressed size, entry count, ...)."""


class UnsafePickleError(FormatError):
    """A pickle referenced a global outside the allowlist."""

    code = "SEC001"


class InputError(Rpa2SrcError):
    """The input path cannot be understood as a Ren'Py game or file."""
