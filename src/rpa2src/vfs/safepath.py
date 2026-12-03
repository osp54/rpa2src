"""Map untrusted logical paths to safe relative paths inside an output root."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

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


def resolve_inside(root: Path, relative: str) -> Path:
    """Join ``relative`` onto ``root`` and verify the result stays inside ``root``.

    Intermediate symlinks are not followed: any existing symlink component is an error.
    """
    root = root.resolve()
    target = root.joinpath(*PurePosixPath(relative).parts)
    cur = root
    for part in PurePosixPath(relative).parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"refusing to write through symlink {cur}")
    if not target.resolve().is_relative_to(root):
        raise ValueError(f"path escapes output root: {relative}")
    return target
