"""Round-trip check for the decompiler: decompile → recompile with a Ren'Py SDK → same AST.

Reusable from tests and from the command line::

    PYTHONPATH=src python tests/decompile/roundtrip.py --sdk /path/to/renpy-8.3.7-sdk \
        path/to/game [--template path/to/project]

For every ``.rpyc`` under the given game directory the original AST and the AST of the
recompiled decompiled source are dumped with ``dump_ast(comparable=True)`` and compared.
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from rpa2src.decompiler import DecompileOptions, decompile, dump_ast, load_rpyc, scan

SDK_ENV = "RPA2SRC_TEST_SDK"
SCRIPT_SUFFIXES = (".rpy", ".rpyc", ".rpym", ".rpymc", ".rpyb")


@dataclass
class RoundTripResult:
    name: str  # path relative to game/, e.g. "script.rpyc"
    ok: bool
    detail: str = ""


def find_sdks() -> list[Path]:
    """SDK directories from ``RPA2SRC_TEST_SDK`` (``os.pathsep``-separated)."""
    value = os.environ.get(SDK_ENV, "")
    return [Path(p) for p in value.split(os.pathsep) if p and (Path(p) / "renpy.sh").exists()]


def sdk_version(sdk: Path) -> str:
    """Best-effort version string of an SDK (``8.3.7``), from its directory name."""
    name = sdk.resolve().name
    if name.startswith("renpy-") and name.endswith("-sdk"):
        return name[len("renpy-"):-len("-sdk")]
    return name


def compile_project(sdk: Path, project: Path, *, timeout: float = 900) -> None:
    """Run ``renpy.sh <project> compile`` headless; raise RuntimeError on failure."""
    env = dict(os.environ)
    env.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    # Ren'Py keeps persistent data under ~/.renpy; keep it out of the real home directory
    env["HOME"] = str(project.parent / "home")
    Path(env["HOME"]).mkdir(exist_ok=True)
    proc = subprocess.run(
        [str(sdk / "renpy.sh"), str(project), "compile"],
        cwd=sdk,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    errors = project / "errors.txt"
    traceback = project / "traceback.txt"
    if proc.returncode != 0 or errors.exists() or traceback.exists():
        details = proc.stdout[-2000:] + proc.stderr[-2000:]
        for f in (errors, traceback):
            if f.exists():
                details += f"\n--- {f.name}\n" + f.read_text(errors="replace")[-4000:]
        raise RuntimeError(f"Ren'Py compile failed (rc={proc.returncode}):\n{details}")


def version_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for part in version.split("."):
        if not part.isdigit():
            break
        parts.append(int(part))
    return tuple(parts)


def compile_sources(sdk: Path, sources: Path, workdir: Path,
                    *, exclude: Iterable[str] = ()) -> Path:
    """Copy the ``.rpy`` files under ``sources`` into a fresh project and compile it.

    Returns the project's ``game`` directory holding the new ``.rpyc`` files.
    """
    project = workdir / "source-project"
    if project.exists():
        shutil.rmtree(project)
    game = project / "game"
    excluded = set(exclude)
    for path in sorted(sources.rglob("*.rpy")):
        rel = path.relative_to(sources).as_posix()
        if rel in excluded or path.name.endswith(".expected.rpy"):
            continue
        target = game / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    compile_project(sdk, project)
    return game


def _diff(a: str, b: str, limit: int = 60) -> str:
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), "original",
                                      "recompiled", n=2, lineterm=""))
    return "\n".join(lines[:limit])


def roundtrip(
    sdk: Path,
    cases: dict[str, bytes],
    workdir: Path,
    *,
    template: Path | None = None,
    options: DecompileOptions | None = None,
) -> list[RoundTripResult]:
    """Decompile ``cases`` (game-relative ``.rpyc`` path → bytes), recompile, compare.

    ``template`` is a project directory whose non-script files (images, fonts, ...) are
    copied into the work project first, for scripts that need them at init time.
    """
    project = workdir / "project"
    game = project / "game"
    if project.exists():
        shutil.rmtree(project)
    if template is not None:
        shutil.copytree(
            template, project,
            ignore=lambda d, names: [n for n in names
                                     if n.endswith(SCRIPT_SUFFIXES)
                                     or n in ("cache", "saves", "errors.txt", "traceback.txt",
                                              "log.txt")],
        )
    game.mkdir(parents=True, exist_ok=True)

    options = with_scanned_sl_names(cases, options)
    if options.renpy_version is None and version_tuple(sdk_version(sdk)):
        # the output is for this SDK: no syntax it predates (e.g. `init offset` < 6.99.10)
        options = dataclasses.replace(options, renpy_version=version_tuple(sdk_version(sdk)))
    results: dict[str, RoundTripResult] = {}
    originals: dict[str, str] = {}
    for name, data in sorted(cases.items()):
        try:
            script = load_rpyc(data, options)
            text = decompile(script, options).text
        except Exception as e:  # report and go on with the other files
            results[name] = RoundTripResult(name, False, f"decompile: {type(e).__name__}: {e}")
            continue
        originals[name] = dump_ast(script, comparable=True)
        target = game / (name[:-1] if name.endswith("c") else name + ".rpy")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    try:
        compile_project(sdk, project)
    except RuntimeError as e:
        for name in originals:
            results[name] = RoundTripResult(name, False, str(e))
        return [results[k] for k in sorted(results)]

    for name, original in originals.items():
        recompiled_path = game / name
        if not recompiled_path.exists():
            results[name] = RoundTripResult(name, False, "no .rpyc produced")
            continue
        recompiled = dump_ast(load_rpyc(recompiled_path.read_bytes(), options),
                              comparable=True)
        if recompiled == original:
            results[name] = RoundTripResult(name, True)
        else:
            results[name] = RoundTripResult(name, False, _diff(original, recompiled))
    return [results[k] for k in sorted(results)]


def with_scanned_sl_names(cases: dict[str, bytes],
                          options: DecompileOptions | None) -> DecompileOptions:
    """``options`` plus the creator-defined screen language statements found by ``scan``."""
    options = options or DecompileOptions()
    names = {}
    for data in cases.values():
        try:
            names.update(scan(load_rpyc(data, options)).sl_displayables)
        except Exception:  # the decompile step reports broken files
            continue
    names.update(options.sl_custom_names)
    return dataclasses.replace(options, sl_custom_names=names)


def collect_cases(game: Path, names: Iterable[str] | None = None) -> dict[str, bytes]:
    """``.rpyc`` files under ``game`` keyed by their game-relative path."""
    cases = {}
    for path in sorted(game.rglob("*.rpyc")):
        rel = path.relative_to(game).as_posix()
        if rel.startswith(("cache/", "saves/")):
            continue
        if names is None or rel in names:
            cases[rel] = path.read_bytes()
    return cases


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sdk", type=Path, required=True)
    ap.add_argument("--template", type=Path, help="project to copy assets from")
    ap.add_argument("--workdir", type=Path)
    ap.add_argument("game", type=Path, help="directory holding the original .rpyc files")
    args = ap.parse_args(argv)
    workdir = args.workdir or Path(tempfile.mkdtemp(prefix="rpa2src-rt-"))
    results = roundtrip(args.sdk, collect_cases(args.game), workdir, template=args.template)
    for r in results:
        print(("PASS " if r.ok else "FAIL ") + r.name)
        if not r.ok:
            print("    " + r.detail.replace("\n", "\n    "))
    passed = sum(r.ok for r in results)
    print(f"{passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
