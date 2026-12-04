"""Decompile what nothing else could with PyLingual: ``--plugin rpa2src.contrib.pylingual``.

PyLingual (https://github.com/syssec-utd/pylingual, GPLv3) decompiles Python 3.6-3.13
bytecode with language models. It gets most modules right that depyo and pycdc do not,
but it needs PyTorch and about 2.5 GB of models from Hugging Face, takes ~25 s to load
them and ~10 s a module on a CPU. So it is not part of rpa2src: install it apart (its own
virtual environment is best) and load this plugin, which runs it once, after every other
decompiler, on the modules they did not get right. Its output counts only if it compiles
back into the same bytecode, as for every other decompiler.

Settings (environment variables):

- ``RPA2SRC_PYLINGUAL``: the command, default ``pylingual`` on PATH;
- ``RPA2SRC_PYLINGUAL_TIMEOUT``: seconds per module, default 300.

PyLingual reads its models from the Hugging Face cache (``HF_HOME``); set
``HF_HUB_OFFLINE=1`` once they are there. It is given copies of the modules under
neutral names in a temporary folder, and runs in that folder.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

NAME = "pylingual"
VERSION = "1"

SUPPORTED = ((3, 6), (3, 13))


def _command() -> list[str]:
    raw = os.environ.get("RPA2SRC_PYLINGUAL", "").strip()
    parts = shlex.split(raw, posix=os.name != "nt") if raw else ["pylingual"]
    exe = shutil.which(parts[0])
    if exe is None:
        raise RuntimeError(f"PyLingual not found ({parts[0]}); install it, or set "
                           "RPA2SRC_PYLINGUAL to its command")
    return [exe, *parts[1:]]


def _timeout() -> int:
    try:
        return max(1, int(os.environ.get("RPA2SRC_PYLINGUAL_TIMEOUT", "300")))
    except ValueError:
        return 300


def decompile(files: list[tuple[Path, tuple[int, int]]]) -> dict[Path, str]:
    """``{path: source}`` for the modules PyLingual produced anything for."""
    lo, hi = SUPPORTED
    todo = [p for p, v in files if lo <= v <= hi]
    if not todo:
        return {}
    cmd, per_file = _command(), _timeout()
    with tempfile.TemporaryDirectory(prefix="rpa2src-pylingual-") as tmp:
        work = Path(tmp)
        src, out = work / "in", work / "out"
        src.mkdir()
        names: dict[str, Path] = {}
        for i, path in enumerate(todo):
            name = f"m{i:05d}"
            shutil.copyfile(path, src / f"{name}.pyc")
            names[name] = path
        log = work / "pylingual.log"
        with log.open("wb") as err:
            proc = subprocess.run(
                [*cmd, "-q", "--timeout", str(per_file), "-o", str(out), str(src)],
                cwd=work, stdin=subprocess.DEVNULL, stdout=err, stderr=err, check=False,
                timeout=120 + len(todo) * (per_file + 30))
        texts: dict[Path, str] = {}
        for name, path in names.items():
            result = out / f"decompiled_{name}.py"
            if result.is_file():
                texts[path] = result.read_text("utf-8", errors="replace")
        if not texts and proc.returncode != 0:
            tail = log.read_text("utf-8", errors="replace").strip().splitlines()
            raise RuntimeError(f"PyLingual failed (exit code {proc.returncode})"
                               + (f": {tail[-1][:200]}" if tail else ""))
        return texts


def register(registry: Any) -> None:
    _command()  # fail now, with the reason, rather than after the other decompilers
    registry.add_pyc_batch_decompiler(decompile)
