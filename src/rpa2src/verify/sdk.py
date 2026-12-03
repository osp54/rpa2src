"""Ren'Py SDKs for `verify`: locate, cache, download, run headless (DESIGN §5.9)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rpa2src.errors import InputError, Rpa2SrcError
from rpa2src.probe.version import detect_version

DOWNLOAD_URL = "https://www.renpy.org/dl/{v}/renpy-{v}-sdk.tar.bz2"
MAX_DOWNLOAD = 2 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class Sdk:
    root: Path
    version: tuple[int, int, int] | None

    @property
    def text(self) -> str:
        return ".".join(map(str, self.version)) if self.version else "unknown"


def cache_dir() -> Path:
    """``$RPA2SRC_CACHE_DIR`` or the platform cache directory, with an ``sdk`` subfolder."""
    env = os.environ.get("RPA2SRC_CACHE_DIR")
    if env:
        base = Path(env).expanduser()
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "rpa2src"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches" / "rpa2src"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "rpa2src"
    return base / "sdk"


def parse_version(text: str) -> tuple[int, int, int]:
    parts = text.strip().split(".")
    try:
        nums = [int(p) for p in parts[:3]]
    except ValueError:
        raise InputError(f"bad Ren'Py version {text!r}", code="IN041",
                         hint="use X.Y.Z, e.g. 8.3.7") from None
    if len(nums) != 3:
        raise InputError(f"bad Ren'Py version {text!r}", code="IN041",
                         hint="use X.Y.Z, e.g. 8.3.7")
    return nums[0], nums[1], nums[2]


def open_sdk(path: Path) -> Sdk:
    root = path.expanduser().resolve()
    if not (root / "renpy").is_dir() or not (root / "renpy.py").is_file():
        raise InputError(f"{path} is not a Ren'Py SDK (no renpy/ and renpy.py)", code="VER020")
    return Sdk(root, detect_version(root, None).version)


def find_cached(version: tuple[int, int, int]) -> Sdk | None:
    text = ".".join(map(str, version))
    candidate = cache_dir() / f"renpy-{text}-sdk"
    if (candidate / "renpy.py").is_file():
        return open_sdk(candidate)
    return None


def _safe_members(tar: tarfile.TarFile, dest: Path) -> list[tarfile.TarInfo]:
    """Members that stay inside ``dest``; links must point inside too (pre-3.12 fallback)."""
    members = []
    root = dest.resolve()
    for m in tar.getmembers():
        target = (root / m.name).resolve()
        if not target.is_relative_to(root):
            raise Rpa2SrcError(f"SDK archive member escapes the target: {m.name}", code="VER023")
        if m.issym() or m.islnk():
            link = (target.parent / m.linkname).resolve() if m.issym() else (
                root / m.linkname).resolve()
            if not link.is_relative_to(root):
                raise Rpa2SrcError(f"SDK archive link escapes the target: {m.name}",
                                   code="VER023")
        if m.isdev():
            continue
        members.append(m)
    return members


def download(
    version: tuple[int, int, int],
    progress: Callable[[int, int], None] | None = None,
) -> Sdk:
    """Download the SDK tarball from renpy.org into the cache and unpack it."""
    text = ".".join(map(str, version))
    dest_root = cache_dir()
    dest_root.mkdir(parents=True, exist_ok=True)
    final = dest_root / f"renpy-{text}-sdk"
    if (final / "renpy.py").is_file():
        return open_sdk(final)
    url = DOWNLOAD_URL.format(v=text)
    with tempfile.TemporaryDirectory(prefix="rpa2src-sdk-", dir=dest_root) as tmp:
        archive = Path(tmp) / "sdk.tar.bz2"
        try:
            with urllib.request.urlopen(url, timeout=60) as resp, archive.open("wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                while chunk := resp.read(1 << 20):
                    done += len(chunk)
                    if done > MAX_DOWNLOAD:
                        raise Rpa2SrcError("SDK download is unexpectedly large", code="VER022")
                    out.write(chunk)
                    if progress:
                        progress(done, total)
        except OSError as e:
            raise Rpa2SrcError(f"cannot download Ren'Py SDK {text}: {e}", code="VER021",
                               hint=f"download {url} yourself and pass --sdk") from e
        unpack = Path(tmp) / "unpacked"
        unpack.mkdir()
        with tarfile.open(archive, "r:bz2") as tar:
            if hasattr(tarfile, "data_filter"):
                tar.extractall(unpack, filter="data")
            else:  # pragma: no cover - Python < 3.11.4
                tar.extractall(unpack, members=_safe_members(tar, unpack))
        inner = [p for p in unpack.iterdir() if (p / "renpy.py").is_file()]
        if len(inner) != 1:
            raise Rpa2SrcError(f"unexpected layout of the SDK archive {url}", code="VER023")
        shutil.move(str(inner[0]), final)
    return open_sdk(final)


def _windows_python(sdk: Sdk) -> Path:
    lib = sdk.root / "lib"
    for name in ("py3-windows-x86_64", "py2-windows-x86_64", "windows-x86_64",
                 "py3-windows-i686", "py2-windows-i686", "windows-i686"):
        exe = lib / name / "python.exe"
        if exe.is_file():
            return exe
    raise Rpa2SrcError(f"no Windows Python found in {lib}", code="VER024")


def command(sdk: Sdk, project: Path, *args: str) -> list[str]:
    """The command line that runs ``renpy <project> <args>`` with this SDK, headless."""
    if sys.platform == "win32":
        return [str(_windows_python(sdk)), "-EO", str(sdk.root / "renpy.py"), str(project),
                *args]
    return ["sh", str(sdk.root / "renpy.sh"), str(project), *args]


def compile_project(sdk: Sdk, project: Path, *, timeout: float = 1800) -> None:
    """``renpy <project> compile`` headless, with HOME/APPDATA kept out of the user's."""
    home = project.parent / "home"
    home.mkdir(exist_ok=True)
    env = {**os.environ, "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy",
           "HOME": str(home), "APPDATA": str(home), "RENPY_NO_STEAM": "1"}
    for name in ("errors.txt", "traceback.txt"):
        (project / name).unlink(missing_ok=True)
    try:
        proc = subprocess.run(command(sdk, project, "compile"), cwd=sdk.root, env=env,
                              capture_output=True, text=True, errors="replace",
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired as e:
        raise Rpa2SrcError(f"Ren'Py compile timed out after {timeout:.0f}s",
                           code="VER031") from e
    except OSError as e:
        raise Rpa2SrcError(f"cannot run the Ren'Py SDK: {e}", code="VER030") from e
    problems = [project / n for n in ("errors.txt", "traceback.txt") if (project / n).exists()]
    if proc.returncode != 0 or problems:
        details = "\n".join(p.read_text("utf-8", "replace")[-4000:] for p in problems)
        details = details or (proc.stdout[-2000:] + proc.stderr[-2000:])
        raise Rpa2SrcError(
            f"Ren'Py {sdk.text} could not compile the project (exit {proc.returncode}):\n"
            + details.strip(), code="VER032",
            hint="the decompiled source may have a syntax error; see the message above")
