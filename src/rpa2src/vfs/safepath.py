"""Map untrusted logical paths to safe relative paths inside an output root."""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

_WIN_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_BAD_CHARS = re.compile(r'[\x00-\x1f<>:"|?*]')


def sanitize(logical: str) -> tuple[str, bool]:
    """Return (safe relative posix path, changed?).

    Rejects nothing: unsafe components are rewritten so every file still gets written,
    and the caller records the rename. Guarantees: relative, no '..', no empty or
    Windows-reserved components, no characters illegal on Windows.
    """
    parts: list[str] = []
    for comp in logical.replace("\\", "/").split("/"):
        if comp in ("", "."):
            continue
        if comp == "..":
            comp = "__"
        comp = _BAD_CHARS.sub("_", comp)
        comp = comp.rstrip(" .") or "_"
        if comp.split(".", 1)[0].lower() in _WIN_RESERVED:
            comp = "_" + comp
        parts.append(comp)
    if not parts:
        parts = ["_"]
    safe = str(PurePosixPath(*parts))
    return safe, safe != logical


def _is_link(p: Path) -> bool:
    if p.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)  # Python 3.12+
    return bool(is_junction and is_junction(p))


def resolve_inside(root: Path, relative: str) -> Path:
    """Join ``relative`` onto ``root`` and verify the result stays inside ``root``.

    The check is lexical (no ``..``, no absolute or drive-qualified parts, no ``:`` or
    backslashes) plus a refusal of any existing symlink or junction component. It does
    not call ``resolve()`` on the target: on Windows that races with other threads
    creating the same parent directories.
    """
    root = root.resolve()
    rel = PurePosixPath(relative)
    parts = rel.parts
    if not parts or rel.is_absolute():
        raise ValueError(f"path escapes output root: {relative}")
    for part in parts:
        if part in ("..", ".") or "\\" in part or ":" in part or PureWindowsPath(part).drive:
            raise ValueError(f"path escapes output root: {relative}")
    cur = root
    for part in parts:
        cur = cur / part
        if _is_link(cur):
            raise ValueError(f"refusing to write through symlink {cur}")
    return cur
