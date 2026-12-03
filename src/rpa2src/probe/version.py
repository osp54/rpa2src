"""Detect the Ren'Py version from the evidence a distribution carries (DESIGN §5.3)."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Confidence = Literal["high", "medium", "low", "none"]
_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}

MIN_SUPPORTED = (6, 18, 0)

_TUPLE_RE = re.compile(r"version_tuple\s*=\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")
_VERSION_STR_RE = re.compile(r"""^\s*version\s*=\s*['"](?:Ren'Py\s+)?(\d+)\.(\d+)\.(\d+)""", re.M)
_BYTES_RE = re.compile(rb"Ren'Py (\d+)\.(\d+)\.(\d+)(?:\.\d+)?")
_LOG_RE = re.compile(r"Ren'Py (\d+)\.(\d+)\.(\d+)(\.\d+)?")


@dataclass(frozen=True)
class Evidence:
    source: str
    value: str
    confidence: Confidence
    version: tuple[int, int, int] | None = None
    python: int | None = None


@dataclass
class RenpyVersion:
    version: tuple[int, int, int] | None
    python: int | None
    confidence: Confidence
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def text(self) -> str:
        return ".".join(map(str, self.version)) if self.version else "unknown"

    @property
    def supported(self) -> bool:
        return self.version is None or self.version >= MIN_SUPPORTED

    def to_json(self) -> dict[str, object]:
        return {
            "version": self.text if self.version else None,
            "python": self.python,
            "confidence": self.confidence,
            "evidence": [{"source": e.source, "value": e.value} for e in self.evidence],
        }


def _v(m: re.Match[str] | re.Match[bytes]) -> tuple[int, int, int]:
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _read_text(p: Path, limit: int = 1 << 20) -> str | None:
    try:
        with p.open("rb") as f:
            return f.read(limit).decode("utf-8", "replace")
    except OSError:
        return None


def _engine_evidence(root: Path) -> list[Evidence]:
    out: list[Evidence] = []
    renpy_dir = root / "renpy"
    if not renpy_dir.is_dir():
        return out
    for name in ("vc_version.py", "__init__.py"):
        text = _read_text(renpy_dir / name)
        if text is None:
            continue
        m = _TUPLE_RE.search(text) or _VERSION_STR_RE.search(text)
        if m:
            out.append(Evidence(f"renpy/{name}", m.group(0).strip(), "high", _v(m)))
            return out
    # Compiled-only engine: search the bytecode for the version string.
    for pattern in ("__init__.py[co]", "vc_version.py[co]", "__pycache__/__init__*.pyc"):
        for p in sorted(renpy_dir.glob(pattern)):
            try:
                m2 = _BYTES_RE.search(p.read_bytes())
            except OSError:
                continue
            if m2:
                rel = p.relative_to(root).as_posix()
                out.append(Evidence(rel, m2.group(0).decode(), "high", _v(m2)))
                return out
    return out


def _log_evidence(root: Path) -> list[Evidence]:
    text = _read_text(root / "log.txt", 64 * 1024)
    if text:
        m = _LOG_RE.search(text)
        if m:
            return [Evidence("log.txt", m.group(0), "high", _v(m))]
    return []


def _script_version_evidence(game_dir: Path) -> list[Evidence]:
    text = _read_text(game_dir / "script_version.txt", 4096)
    if not text:
        return []
    try:
        value = ast.literal_eval(text.strip())
    except (ValueError, SyntaxError):
        return []
    if isinstance(value, tuple) and len(value) >= 3 and all(isinstance(x, int) for x in value[:3]):
        ver = (value[0], value[1], value[2])
        return [Evidence("game/script_version.txt", text.strip(), "medium", ver)]
    return []


def _lib_evidence(root: Path) -> list[Evidence]:
    lib = root / "lib"
    if not lib.is_dir():
        return []
    for p in sorted(lib.iterdir()):
        name = p.name
        if name.startswith("py3-") or re.fullmatch(r"python3\.\d+", name):
            return [Evidence("lib/", name, "medium", python=3)]
        if name.startswith("py2-") or name == "python2.7":
            return [Evidence("lib/", name, "medium", python=2)]
    return []


def detect_version(root: Path, game_dir: Path | None) -> RenpyVersion:
    evidence = [*_engine_evidence(root), *_log_evidence(root)]
    if game_dir is not None:
        evidence += _script_version_evidence(game_dir)
    evidence += _lib_evidence(root)

    best: Evidence | None = None
    for e in evidence:
        if e.version and (best is None or _RANK[e.confidence] > _RANK[best.confidence]):
            best = e
    python = next((e.python for e in evidence if e.python), None)
    if python is None and best is not None and best.version:
        python = 3 if best.version[0] >= 8 else 2
    if best is None:
        return RenpyVersion(None, python, "low" if python else "none", evidence)
    return RenpyVersion(best.version, python, best.confidence, evidence)
