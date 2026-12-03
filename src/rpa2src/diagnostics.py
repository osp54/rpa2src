"""Structured diagnostics: stable code, level, location, message, hint.

Codes are grouped by area (see docs/DESIGN.md §5.11):
IN, VER, ARC, VFS, RPYC, DEC, PRJ, INJ, SEC.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class Level(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class Diagnostic:
    code: str
    level: Level
    message: str
    path: str | None = None
    line: int | None = None
    hint: str | None = None

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["level"] = self.level.value
        return {k: v for k, v in data.items() if v is not None}

    def format(self) -> str:
        loc = ""
        if self.path:
            loc = self.path + (f":{self.line}" if self.line else "") + "  "
        text = f"{self.code} {loc}{self.message}"
        if self.hint:
            text += f"\n       hint: {self.hint}"
        return text


def info(code: str, message: str, **kw: Any) -> Diagnostic:
    return Diagnostic(code, Level.INFO, message, **kw)


def warning(code: str, message: str, **kw: Any) -> Diagnostic:
    return Diagnostic(code, Level.WARNING, message, **kw)


def error(code: str, message: str, **kw: Any) -> Diagnostic:
    return Diagnostic(code, Level.ERROR, message, **kw)
