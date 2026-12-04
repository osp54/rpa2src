"""Output directory policy (--if-exists), atomic writes and the manifest file."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Literal

from rpa2src.errors import InputError
from rpa2src.vfs.safepath import resolve_inside

IfExists = Literal["fail", "resume", "overwrite"]
META_DIR = ".rpa2src"
MANIFEST = "manifest.json"
TMP_SUFFIX = ".rpa2src-tmp"


@dataclass
class PreviousRun:
    manifest: dict[str, Any]
    done: dict[str, tuple[int, str]] = field(default_factory=dict)  # path -> (size, sha256)


def _load_manifest(out: Path) -> dict[str, Any] | None:
    p = out / META_DIR / MANIFEST
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def prepare_output(
    out: Path, policy: IfExists, *, input_root: Path, schema: str
) -> PreviousRun | None:
    """Validate/prepare ``out`` according to the --if-exists policy.

    Returns the previous run for ``resume`` (files that can be skipped), else None.
    """
    out_r = out.resolve()
    in_r = input_root.resolve()
    if out_r == in_r or out_r.is_relative_to(in_r):
        raise InputError(
            f"output {out} is inside the input {input_root}", code="IN020",
            hint="choose an output directory outside the game folder",
        )
    if not out.exists() or (out.is_dir() and not any(out.iterdir())):
        return None
    if not out.is_dir():
        raise InputError(f"output {out} exists and is not a directory", code="IN021")

    manifest = _load_manifest(out)
    same_input = bool(manifest) and manifest.get("input", {}).get("path") == str(in_r)  # type: ignore[union-attr]
    if policy == "fail":
        hint = "use --if-exists overwrite or --resume" if manifest else "choose another -o"
        raise InputError(f"output {out} already exists and is not empty", code="IN022", hint=hint)
    if manifest is None or manifest.get("schema") != schema:
        raise InputError(
            f"output {out} was not created by this rpa2src command; refusing to {policy} it",
            code="IN023", hint="choose an empty or new output directory",
        )
    if policy == "overwrite":
        for f in manifest.get("files", []):
            try:  # the manifest is data: never follow it out of the output folder
                p = resolve_inside(out, str(f["path"]))
            except (KeyError, TypeError, ValueError):
                continue
            if p.is_file() and not p.is_symlink():
                p.unlink()
        shutil.rmtree(out / META_DIR, ignore_errors=True)
        return None
    if not same_input:
        raise InputError(
            f"output {out} was produced from a different input", code="IN024",
            hint="use --if-exists overwrite to rebuild it",
        )
    done = {
        f["path"]: (int(f.get("size", -1)), str(f.get("sha256", "")))
        for f in manifest.get("files", [])
        if f.get("status") == "written"
    }
    return PreviousRun(manifest, done)


def _replace(src: Path, dst: Path, attempts: int = 8) -> None:
    """os.replace, retried on Windows where scanners briefly lock freshly written files."""
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or i == attempts - 1:
                raise
            time.sleep(0.01 * 2**i)


@contextmanager
def atomic_writer(target: Path) -> Iterator[IO[bytes]]:
    """Write to a temp file next to ``target`` and rename it into place on success."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + TMP_SUFFIX)
    f = tmp.open("wb")
    try:
        yield f
        f.close()
        _replace(tmp, target)
    except BaseException:
        f.close()
        tmp.unlink(missing_ok=True)
        raise


def copy_stream(src: IO[bytes], target: Path, bufsize: int = 1 << 20) -> tuple[int, str]:
    """Stream ``src`` into ``target`` atomically. Returns (size, sha256 hex)."""
    h = hashlib.sha256()
    size = 0
    with atomic_writer(target) as dst:
        while chunk := src.read(bufsize):
            h.update(chunk)
            dst.write(chunk)
            size += len(chunk)
    return size, h.hexdigest()


def write_manifest(out: Path, manifest: dict[str, Any]) -> Path:
    p = out / META_DIR / MANIFEST
    with atomic_writer(p) as f:
        f.write(json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8") + b"\n")
    return p
