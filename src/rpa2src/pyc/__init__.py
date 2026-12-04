"""Decompiling a game's own Python bytecode into source that is proven to match it.

A decompiler (a backend) turns a ``.pyc`` into source; that source only counts once the
Python the bytecode was made for compiles it back into the same code objects (see
:mod:`rpa2src.pyc.verifier`). That interpreter is usually the one in the Ren'Py SDK of
the game's version, which ships the exact Python the game ran on. Checking only compiles
the source, it never runs it.

Backends, tried in this order until one verifies:

- plugins (``Registry.add_pyc_decompiler``);
- ``--pyc-decompiler CMD``: any program that prints the source of the file it is given,
  such as ``pycdc`` (Python 3.9-3.12, partly);
- ``uncompyle6`` and ``depyo`` when they are installed (``pip install rpa2src[pyc]``):
  uncompyle6 for Python 2.7 (Ren'Py 6 and 7), depyo for every version;
- batch plugins (``Registry.add_pyc_batch_decompiler``), once, on whatever is left: a
  decompiler that is slow to start, such as :mod:`rpa2src.contrib.pylingual`.

The built-in backends run in their own process per file, with a time limit.
"""

from __future__ import annotations

import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

PyVersion = tuple[int, int]

#: final magic number of each Python version Ren'Py has shipped (and a few around them)
MAGIC: dict[int, PyVersion] = {
    62211: (2, 7), 3379: (3, 6), 3394: (3, 7), 3413: (3, 8), 3425: (3, 9), 3439: (3, 10),
    3495: (3, 11), 3531: (3, 12), 3571: (3, 13), 3627: (3, 14),
}

DECOMPILE_TIMEOUT = 120.0


def bytecode_version(head: bytes) -> PyVersion | None:
    """The Python version a ``.pyc``/``.pyo`` was compiled by, from its first bytes."""
    if len(head) < 4 or head[2:4] != b"\r\n":
        return None
    return MAGIC.get(int.from_bytes(head[:2], "little"))


def version_text(v: PyVersion | None) -> str:
    return f"{v[0]}.{v[1]}" if v else "unknown"


# -- Interpreters that verify ------------------------------------------------------------


@dataclass(frozen=True)
class Interpreter:
    exe: Path
    version: PyVersion
    origin: str                        # "Ren'Py SDK 8.5.3", "--pyc-python", "PATH"
    env: dict[str, str] = field(default_factory=dict, compare=False, repr=False)

    def run(self, args: Sequence[str], *, timeout: float,
            cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        # -S: the SDKs' interpreters have no site.py to speak of
        return subprocess.run([str(self.exe), "-S", "-W", "ignore", *args], env=self.env,
                              cwd=cwd, capture_output=True, text=True, errors="replace",
                              timeout=timeout, check=False)


_PROBE = "import sys; sys.stdout.write('%d.%d' % sys.version_info[:2])"


def probe(exe: Path, env: dict[str, str] | None = None, origin: str = "") -> Interpreter | None:
    """The interpreter at ``exe`` if it runs, with its version."""
    env = dict(os.environ if env is None else env)
    try:
        proc = subprocess.run([str(exe), "-S", "-c", _PROBE], env=env, capture_output=True,
                              text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    try:
        major, minor = (int(x) for x in proc.stdout.strip().split("."))
    except ValueError:
        return None
    return Interpreter(exe, (major, minor), origin or str(exe), env)


_SDK_PYTHONS = {
    "linux": ("py3-linux-x86_64/python", "py2-linux-x86_64/python", "linux-x86_64/python",
              "py3-linux-aarch64/python", "linux-i686/python"),
    "win32": ("py3-windows-x86_64/python.exe", "py2-windows-x86_64/python.exe",
              "windows-x86_64/python.exe", "windows-i686/python.exe"),
    "darwin": ("py3-mac-universal/python", "py2-mac-x86_64/python", "mac-x86_64/python",
               "darwin-x86_64/python"),
}


def sdk_interpreter(root: Path, label: str = "") -> Interpreter | None:
    """The Python inside a Ren'Py SDK (``lib/<platform>/python``)."""
    platform = "linux" if sys.platform.startswith("linux") else sys.platform
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    if (root / "lib" / "pythonlib2.7").is_dir():  # 6.x: the standard library lives apart
        env["PYTHONPATH"] = str(root / "lib" / "pythonlib2.7")
    for rel in _SDK_PYTHONS.get(platform, ()):
        exe = root / "lib" / rel
        if exe.is_file():
            found = probe(exe, env, label or f"Ren'Py SDK {root.name}")
            if found:
                return found
    return None


def find_interpreter(version: PyVersion, *, explicit: Path | None = None,
                     sdk_roots: Iterable[Path] = ()) -> Interpreter | None:
    """A Python ``version`` to verify with: ``explicit``, then the SDKs, then PATH."""
    if explicit is not None:
        found = probe(explicit, origin="--pyc-python")
        if found is None:
            found = sdk_interpreter(explicit, "--pyc-python")  # an SDK folder
        return found if found and found.version == version else None
    for root in sdk_roots:
        found = sdk_interpreter(root)
        if found and found.version == version:
            return found
    for name in (f"python{version[0]}.{version[1]}", f"python{version[0]}", "python"):
        exe = shutil.which(name)
        if exe:
            found = probe(Path(exe), origin=f"{name} on PATH")
            if found and found.version == version:
                return found
    return None


def cached_sdks(preferred: tuple[int, int, int] | None) -> list[Path]:
    """Cached SDK folders, the game's own version first."""
    from rpa2src.verify.sdk import cache_dir

    base = cache_dir()
    roots = sorted(p for p in base.glob("renpy-*-sdk") if (p / "renpy.py").is_file()) \
        if base.is_dir() else []
    if preferred:
        own = base / f"renpy-{'.'.join(map(str, preferred))}-sdk"
        roots.sort(key=lambda p: p != own)
    return roots


# -- Backends ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Backend:
    name: str
    supports: Callable[[PyVersion], bool]
    #: a command line for one file, or a callable returning the source
    command: Callable[[Path], list[str]] | None = None
    function: Callable[[Path, PyVersion], str | None] | None = None
    #: or a callable given every file at once, returning ``{path: source}``
    batch: Callable[[list[tuple[Path, PyVersion]]], dict[Path, str]] | None = None


def _runner(module: str) -> Callable[[Path], list[str]]:
    # -P: the current directory is not put on sys.path, so nothing there shadows a package
    return lambda p: [sys.executable, "-P", "-m", f"rpa2src.pyc.{module}", str(p)]


def _installed(package: str) -> bool:
    return not getattr(sys, "frozen", False) and importlib.util.find_spec(package) is not None


def uncompyle6_backend() -> Backend | None:
    """Python 2.7 to 3.8 (``pip install rpa2src[pyc]``)."""
    if not _installed("uncompyle6"):
        return None
    return Backend("uncompyle6", lambda v: v <= (3, 8), command=_runner("uncompyle6_runner"))


def depyo_backend() -> Backend | None:
    """Every Python version; after uncompyle6, which is better at 2.7 (``rpa2src[pyc]``)."""
    if not _installed("depyo"):
        return None
    return Backend("depyo", lambda v: True, command=_runner("depyo_runner"))


def command_backend(cmd: str) -> Backend:
    """``--pyc-decompiler``: ``{}`` stands for the file, else it goes at the end."""
    parts = shlex.split(cmd, posix=os.name != "nt")
    name = Path(parts[0]).name if parts else cmd

    def argv(p: Path) -> list[str]:
        if any("{}" in a for a in parts):
            return [a.replace("{}", str(p)) for a in parts]
        return [*parts, str(p)]

    return Backend(name, lambda v: True, command=argv)


def backends(command: str | None) -> list[Backend]:
    from rpa2src import plugins

    out = [Backend(name, lambda v: True, function=fn)
           for name, fn in plugins.registry().pyc_decompilers]
    if command:
        out.append(command_backend(command))
    out += [b for b in (uncompyle6_backend(), depyo_backend()) if b]
    out += [Backend(name, lambda v: True, batch=fn)
            for name, fn in plugins.registry().pyc_batch_decompilers]
    return out


# -- Decompile and verify ----------------------------------------------------------------


@dataclass
class Outcome:
    rel: str                       # logical path of the .pyc
    version: PyVersion | None
    verdict: str = "unsupported"   # identical | equivalent | differs | failed | unsupported
    backend: str | None = None
    detail: str = ""
    source: str | None = None      # the verified source, or the best attempt


def _run_backend(backend: Backend, path: Path, version: PyVersion,
                 timeout: float) -> tuple[str | None, str]:
    try:
        if backend.function is not None:
            return backend.function(path, version), ""
        assert backend.command is not None
        proc = subprocess.run(backend.command(path), capture_output=True, timeout=timeout,
                              check=False)
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout:.0f}s"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    text = proc.stdout.decode("utf-8", "replace")
    if proc.returncode != 0 or not text.strip():
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        return None, (err[-1] if err else f"exit code {proc.returncode}")[:300]
    return text, ""


def _run_batch(backend: Backend, batch: list[Outcome], paths: dict[str, Path]
               ) -> list[tuple[Outcome, str | None, str]]:
    assert backend.batch is not None
    try:
        texts = backend.batch([(paths[o.rel], o.version) for o in batch if o.version])
    except Exception as e:
        return [(o, None, f"{type(e).__name__}: {e}"[:300]) for o in batch]
    out: list[tuple[Outcome, str | None, str]] = []
    for o in batch:
        text = texts.get(paths[o.rel])
        out.append((o, text, "") if text and text.strip() else (o, None, "no source"))
    return out


def verifier_script() -> str:
    return resources.files("rpa2src.pyc").joinpath("verifier.py").read_text("utf-8")


def verify(interpreter: Interpreter, pairs: list[tuple[Path, Path]],
           timeout: float = 1800) -> dict[Path, tuple[str, str]]:
    """``{py: (status, detail)}`` for (pyc, py) pairs, from :mod:`rpa2src.pyc.verifier`."""
    if not pairs:
        return {}
    pairs = [(a.resolve(), b.resolve()) for a, b in pairs]  # it runs in another folder
    with tempfile.TemporaryDirectory(prefix="rpa2src-pyc-") as tmp:
        script = Path(tmp) / "rpa2src_verifier.py"
        script.write_text(verifier_script(), "utf-8")
        listing = Path(tmp) / "pairs.txt"
        listing.write_text("".join(f"{a}\t{b}\n" for a, b in pairs), "utf-8")
        try:
            proc = interpreter.run([str(script), str(listing)], timeout=timeout, cwd=Path(tmp))
            stdout, stderr = proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:  # keep what was checked before the limit
            stdout = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) \
                else (e.stdout or "")
            stderr = f"the check timed out after {timeout:.0f}s"
        except OSError as e:
            stdout, stderr = "", f"{interpreter.origin} did not run: {e}"
    out: dict[Path, tuple[str, str]] = {}
    for line in stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            out[Path(parts[1])] = (parts[0], parts[2])
    for _pyc, py in pairs:
        out.setdefault(py, ("ERROR", (stderr.strip().splitlines() or ["no result"])[-1]))
    return out


def decompile_all(files: list[tuple[str, Path]], interpreters: dict[PyVersion, Interpreter],
                  backend_list: list[Backend], workdir: Path, *, jobs: int = 4,
                  timeout: float = DECOMPILE_TIMEOUT,
                  progress: Callable[[int, int], None] | None = None) -> list[Outcome]:
    """Decompile ``(logical path, .pyc file)`` pairs; each backend in turn on what is left.

    Sources go to ``workdir`` (``<logical>.py``, overwritten per backend). A module is done
    once its source verifies; otherwise the first attempt that compiled is kept.
    """
    outcomes: list[Outcome] = []
    files = [(rel, path.resolve()) for rel, path in files]
    workdir = workdir.resolve()
    for rel, path in files:
        with path.open("rb") as f:
            outcomes.append(Outcome(rel, bytecode_version(f.read(4))))
    paths = dict(files)
    todo = [o for o in outcomes if o.version in interpreters]
    total, done = len(todo), 0
    for backend in backend_list:
        batch = [o for o in todo if o.verdict not in ("identical", "equivalent")
                 and o.version is not None and backend.supports(o.version)]
        if not batch:
            continue

        def run(o: Outcome, backend: Backend = backend) -> tuple[Outcome, str | None, str]:
            assert o.version is not None
            return (o, *_run_backend(backend, paths[o.rel], o.version, timeout))

        attempts: dict[PyVersion, list[tuple[Outcome, Path, str]]] = {}
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            results_iter = (_run_batch(backend, batch, paths) if backend.batch is not None
                            else pool.map(run, batch))
            for o, text, err in results_iter:
                if text is None:
                    if o.verdict == "unsupported":
                        o.verdict, o.backend, o.detail = "failed", backend.name, err
                    continue
                target = workdir / backend.name / o.rel[:-1]  # .pyc/.pyo -> .py
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, "utf-8")
                assert o.version is not None
                attempts.setdefault(o.version, []).append((o, target, text))
        for version, items in attempts.items():
            results = verify(interpreters[version], [(paths[o.rel], t) for o, t, _ in items])
            for o, target, text in items:
                status, detail = results[target.resolve()]
                if status == "OK":
                    o.verdict, o.backend, o.source = detail.split()[0], backend.name, text
                    o.detail = detail
                    done += 1
                    if progress:
                        progress(done, total)
                elif o.source is None or o.verdict in ("failed", "unsupported"):
                    o.verdict = "differs"
                    o.backend, o.detail, o.source = backend.name, f"{status}: {detail}", text
    return outcomes
