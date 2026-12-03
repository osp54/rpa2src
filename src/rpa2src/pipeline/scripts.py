"""Script jobs run in worker processes: scan and decompile one compiled script.

Workers receive bytes and return plain picklable results, so the pool works with the
"spawn" start method (Windows, macOS) and a crash affects only one file.
"""

from __future__ import annotations

import hashlib
import traceback
from dataclasses import dataclass, field
from typing import Any

from rpa2src import diagnostics as dg
from rpa2src.errors import Rpa2SrcError

# Known RPYC_MAGIC values appended to the source before hashing (docs/FORMATS.md §3).
# b"" covers engines that hash the source alone.
KNOWN_RPYC_MAGIC: tuple[bytes, ...] = (b"", b"_2026-08-05")


@dataclass
class ScanOutcome:
    logical: str
    ok: bool
    source_filename: str | None = None
    sl_displayables: dict[str, tuple[str, str]] = field(default_factory=dict)
    config_settings: dict[str, str] = field(default_factory=dict)
    uses_custom_loader: list[str] = field(default_factory=list)
    md5: bytes | None = None
    diagnostics: list[dg.Diagnostic] = field(default_factory=list)


@dataclass
class DecompileOutcome:
    logical: str
    ok: bool
    text: str | None = None
    source_filename: str | None = None
    diagnostics: list[dg.Diagnostic] = field(default_factory=list)


def _plain_str(x: object) -> str:
    """Decompiler values can be fake-class str subclasses (PyExpr); results must pickle."""
    return str.__str__(x) if isinstance(x, str) else str(x)


def _opt_str(x: object) -> str | None:
    return None if x is None else _plain_str(x)


def _plain_diag(d: dg.Diagnostic) -> dg.Diagnostic:
    return dg.Diagnostic(
        _plain_str(d.code), d.level, _plain_str(d.message), _opt_str(d.path),
        None if d.line is None else int(d.line), _opt_str(d.hint),
    )


def _failure(logical: str, e: BaseException, stage: str) -> dg.Diagnostic:
    if isinstance(e, Rpa2SrcError):
        return dg.error(e.code, f"{stage} failed: {e}", path=logical, hint=e.hint)
    tb = traceback.format_exception_only(type(e), e)[-1].strip()
    return dg.error("DEC001", f"{stage} failed: {tb}", path=logical)


def scan_job(logical: str, data: bytes, options: dict[str, Any]) -> ScanOutcome:
    from rpa2src.decompiler import DecompileOptions, load_rpyc, scan
    from rpa2src.formats.rpyc import read_container

    try:
        md5 = read_container(data).md5
        script = load_rpyc(data, DecompileOptions(**options))
        info = scan(script)
    except Exception as e:  # report, never crash the pool
        return ScanOutcome(logical, False, diagnostics=[_failure(logical, e, "scan")])
    return ScanOutcome(
        logical, True, _opt_str(info.source_filename),
        {_plain_str(k): (_plain_str(v[0]), _plain_str(v[1]))
         for k, v in info.sl_displayables.items()},
        {_plain_str(k): _plain_str(v) for k, v in info.config_settings.items()},
        [_plain_str(x) for x in info.uses_custom_loader], md5,
        [_plain_diag(d) for d in script.diagnostics],
    )


def decompile_job(logical: str, data: bytes, options: dict[str, Any]) -> DecompileOutcome:
    from rpa2src.decompiler import DecompileOptions, decompile_rpyc

    try:
        res = decompile_rpyc(data, DecompileOptions(**options))
    except Exception as e:
        return DecompileOutcome(logical, False, diagnostics=[_failure(logical, e, "decompile")])
    return DecompileOutcome(
        logical, True, _plain_str(res.text), _opt_str(res.source_filename),
        [_plain_diag(d) for d in res.diagnostics],
    )


def source_matches(source: bytes, md5: bytes | None) -> bool:
    """True if ``source`` is the .rpy the .rpyc (with trailer ``md5``) was compiled from."""
    if md5 is None:
        return False
    return any(hashlib.md5(source + magic).digest() == md5 for magic in KNOWN_RPYC_MAGIC)


def output_path_for(logical: str, source_filename: str | None) -> str:
    """Where the decompiled source goes, relative to game/ (DESIGN §5.5)."""
    candidate: str | None = None
    if source_filename:
        name = source_filename.replace("\\", "/")
        low = name.lower()
        idx = low.rfind("/game/")
        if idx >= 0:
            candidate = name[idx + len("/game/"):]
        elif low.startswith("game/"):
            candidate = name[len("game/"):]
        elif not name.startswith("/") and ":" not in name and not low.startswith("renpy/"):
            candidate = name
    if not candidate:
        base = logical[:-1] if logical.lower().endswith(("rpyc", "rpymc")) else logical
        candidate = base
    if candidate.lower().endswith("_ren.py"):
        candidate = candidate[: -len("_ren.py")] + ".rpy"
    if not candidate.lower().endswith((".rpy", ".rpym")):
        stem = logical.rsplit("/", 1)[-1]
        candidate = stem[:-1] if stem.lower().endswith(("rpyc", "rpymc")) else stem + ".rpy"
    return candidate
