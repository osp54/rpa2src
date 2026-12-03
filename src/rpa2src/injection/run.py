"""Injection mode: let the running game hand over its own scripts and files (DESIGN §5.10).

⚠ This runs the game. Callers must have the user's consent.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from rpa2src import __version__
from rpa2src import diagnostics as dg
from rpa2src import events as ev
from rpa2src.api import Game
from rpa2src.errors import InputError, Rpa2SrcError
from rpa2src.kinds import signature_mismatch
from rpa2src.pipeline.output import META_DIR, IfExists, prepare_output, write_manifest
from rpa2src.vfs.reader import open_entry

INJECTOR = "zzz_rpa2src_inject.rpy"
SCHEMA = "rpa2src.dump/1"
What = Literal["auto", "scripts", "all"]

# Files the engine may create in the game folder during a launch: (path, kind).
_SIDE_EFFECTS = (("log.txt", "file"), ("traceback.txt", "file"), ("errors.txt", "file"),
                 ("game/cache", "dir"), ("game/saves", "dir"))


@dataclass
class InjectOptions:
    output: Path
    what: What = "auto"
    include: list[str] = field(default_factory=list)
    timeout: float = 300
    launch: bool = True
    command: list[str] | None = None   # custom launcher; default: found in the game folder
    if_exists: IfExists = "fail"
    show_window: bool = False


@dataclass
class InjectResult:
    dump: Path
    renpy: str | None = None
    python: str | None = None
    scripts: int = 0
    files: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)
    diagnostics: list[dg.Diagnostic] = field(default_factory=list)
    seconds: float = 0.0


# ------------------------------------------------------------------------------------------
# What to ask for


def plan_request(game: Game, what: What, include: list[str]) -> dict[str, Any]:
    """The request the payload reads: which files to capture.

    ``auto``: files the offline pass cannot see (unreadable archives, files only the
    game's loaders know) and files whose bytes do not match their extension.
    """
    request: dict[str, Any] = {"files": list(include)}
    if what == "scripts":
        return request
    if what == "all":
        request["all_files"] = True
        return request
    known: list[str] = []
    for e in game.vfs.walk():
        try:
            with open_entry(e) as f:
                head = f.read(16)
        except Exception:
            continue
        if signature_mismatch(e.logical, head):
            request["files"].append(e.logical)
        else:
            known.append(e.logical)
    request["missing_files"] = True
    request["known"] = known
    return request


def render_injector(dump: Path) -> str:
    template = resources.files("rpa2src.injection").joinpath("payload.rpy").read_text("utf-8")
    path = str(dump.resolve())
    return (template
            .replace("@@DUMP_PATH@@", path.replace("\n", " "))
            .replace("@@DUMP_JSON@@", json.dumps(json.dumps(path))))


# ------------------------------------------------------------------------------------------
# Launching


def launch_command(game: Game) -> list[str]:
    root = game.root
    if sys.platform == "win32":
        exes = sorted(p for p in root.glob("*.exe") if not p.stem.endswith("-32"))
        if exes:
            return [str(exes[0])]
    elif game.platform == "mac" and game.layout.executable is not None:
        return [str(game.layout.executable)]
    else:
        shs = sorted(root.glob("*.sh"))
        if shs:
            _check_exec_bits(root, shs[0].stem)
            return ["sh", str(shs[0])]
    raise InputError("cannot find how to launch this game on this system", code="INJ002",
                     hint="use --no-launch and start the game yourself")


def _check_exec_bits(root: Path, name: str) -> None:
    for lib in sorted((root / "lib").glob("*linux-x86_64")):
        binary = lib / name
        if binary.is_file() and not os.access(binary, os.X_OK):
            raise InputError(
                f"{binary.relative_to(root)} is not executable (unpacked without permissions?)",
                code="INJ003", hint=f"chmod +x '{binary}' and try again")


def _env(home: Path, show_window: bool) -> dict[str, str]:
    env = dict(os.environ)
    if not show_window:
        env.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    # Keep the launch away from the player's saves and persistent data.
    env.update(HOME=str(home), APPDATA=str(home), RENPY_NO_STEAM="1")
    return env


# ------------------------------------------------------------------------------------------
# Installing and cleaning up


@dataclass
class _Snapshot:
    files: dict[str, bytes | None]   # path -> previous content (None: did not exist)
    dirs: dict[str, bool]            # path -> existed before


def _snapshot(root: Path) -> _Snapshot:
    files: dict[str, bytes | None] = {}
    dirs: dict[str, bool] = {}
    for rel, kind in _SIDE_EFFECTS:
        p = root / rel
        if kind == "file":
            files[rel] = p.read_bytes() if p.is_file() else None
        else:
            dirs[rel] = p.exists()
    return _Snapshot(files, dirs)


def injector_files(game_dir: Path) -> list[Path]:
    stem = INJECTOR[: -len(".rpy")]
    return [game_dir / INJECTOR, game_dir / f"{stem}.rpyc", game_dir / f"{stem}.rpyc.bak"]


def remove_injector(game_dir: Path) -> list[Path]:
    """Remove the injector and what the engine compiled from it. Returns what was removed."""
    removed = []
    for p in injector_files(game_dir):
        if p.is_file():
            p.unlink()
            removed.append(p)
    return removed


def _restore(root: Path, snap: _Snapshot) -> dict[str, str]:
    """Undo the launch's side effects; returns the texts of new error reports."""
    reports: dict[str, str] = {}
    for rel, before in snap.files.items():
        p = root / rel
        if rel != "log.txt" and p.is_file() and before is None:
            reports[rel] = p.read_text("utf-8", "replace")
        if before is None:
            p.unlink(missing_ok=True)
        else:
            p.write_bytes(before)
    for rel, existed in snap.dirs.items():
        if not existed:
            shutil.rmtree(root / rel, ignore_errors=True)
    return reports


@contextmanager
def installed(game: Game, dump: Path) -> Iterator[_Snapshot]:
    """Install the injector; on exit (also on errors and Ctrl+C) remove everything."""
    game_dir = game.layout.game_dir
    assert game_dir is not None
    if not os.access(game_dir, os.W_OK):
        raise InputError(f"the game folder {game_dir} is not writable", code="INJ001",
                         hint="copy the game somewhere writable and run rpa2src on the copy")
    snap = _snapshot(game.root)
    remove_injector(game_dir)
    (game_dir / INJECTOR).write_text(render_injector(dump), encoding="utf-8")
    try:
        yield snap
    finally:
        remove_injector(game_dir)


# ------------------------------------------------------------------------------------------


def _read_events(path: Path, offset: int) -> tuple[list[dict[str, Any]], int]:
    try:
        with path.open("rb") as f:
            f.seek(offset)
            chunk = f.read()
    except OSError:
        return [], offset
    end = chunk.rfind(b"\n") + 1
    events = []
    for line in chunk[:end].splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events, offset + end


def inject(game: Game, opts: InjectOptions, sink: ev.EventSink = ev.null_sink) -> InjectResult:
    if game.layout.kind != "game" or game.layout.game_dir is None:
        raise InputError("inject needs a game folder", code="IN003")
    if game.layout.source is not None:
        raise InputError(f"injection runs the game, which is not possible from "
                         f"{game.input_path.name} ({game.platform})", code="INJ004",
                         hint="inject works on unpacked PC and Mac games")
    dump = opts.output
    prepare_output(dump, opts.if_exists, input_root=game.root, schema=SCHEMA)
    if dump.exists():
        for name in ("DONE", "FAILED", "progress.ndjson", "manifest.json"):
            (dump / name).unlink(missing_ok=True)
        for sub in ("scripts", "files"):
            shutil.rmtree(dump / sub, ignore_errors=True)
    dump.mkdir(parents=True, exist_ok=True)
    request = plan_request(game, opts.what, opts.include)
    (dump / "request.json").write_text(json.dumps(request), encoding="utf-8")

    command = opts.command or (launch_command(game) if opts.launch else None)
    home = dump / META_DIR / "home"
    home.mkdir(parents=True, exist_ok=True)
    result = InjectResult(dump)
    t0 = time.monotonic()
    reports: dict[str, str] = {}
    proc: subprocess.Popen[bytes] | None = None
    log_path = dump / META_DIR / "game-output.txt"
    try:
        with installed(game, dump) as snap:
            try:
                if command is not None:
                    sink(ev.stage("launch", "start", command=command))
                    with log_path.open("wb") as log:
                        proc = subprocess.Popen(command, cwd=game.root, stdout=log,
                                                stderr=subprocess.STDOUT,
                                                env=_env(home, opts.show_window))
                    sink(ev.stage("launch", "done", pid=proc.pid))
                else:
                    sink(ev.stage("wait", "start", injector=str(game.layout.game_dir / INJECTOR)))
                _wait(dump, proc, opts.timeout, sink)
            finally:
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(10)
                reports = _restore(game.root, snap)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    result.seconds = time.monotonic() - t0
    _finish(game, dump, result, reports, log_path)
    return result


def _wait(dump: Path, proc: subprocess.Popen[bytes] | None, timeout: float,
          sink: ev.EventSink) -> None:
    deadline = time.monotonic() + timeout
    offset = 0
    while True:
        events, offset = _read_events(dump / "progress.ndjson", offset)
        for e in events:
            kind = e.pop("type", "event")
            sink(ev.Event(f"inject.{kind}", e))
        if (dump / "DONE").exists() or (dump / "FAILED").exists():
            if proc is not None:
                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill()
            return
        if proc is not None and proc.poll() is not None:
            return
        if time.monotonic() > deadline:
            raise Rpa2SrcError(f"the game did not produce a dump within {timeout:.0f}s",
                               code="INJ011", hint="raise --timeout, or check that the game "
                               "starts at all; its output is in the dump's .rpa2src/")
        time.sleep(0.2)


def _finish(game: Game, dump: Path, result: InjectResult, reports: dict[str, str],
            log_path: Path) -> None:
    if (dump / "FAILED").exists():
        raise Rpa2SrcError("the injector failed inside the game:\n"
                           + (dump / "FAILED").read_text("utf-8", "replace")[-3000:],
                           code="INJ012")
    if not (dump / "DONE").exists():
        details = "\n".join(f"--- {k}\n{v[-3000:]}" for k, v in reports.items())
        if not details and log_path.is_file():
            details = log_path.read_text("utf-8", "replace")[-3000:]
        raise Rpa2SrcError("the game exited without producing a dump"
                           + (":\n" + details if details else ""), code="INJ010",
                           hint="the game may have crashed during init; see the message above")
    payload = json.loads((dump / "manifest.json").read_text("utf-8"))
    result.renpy = payload.get("renpy")
    result.python = payload.get("python")
    result.scripts = len(payload.get("scripts", []))
    result.files = len(payload.get("files", []))
    result.errors = payload.get("errors", [])
    for err in result.errors:
        result.diagnostics.append(dg.warning(
            "INJ021", "the game could not hand over this file: "
            + err.get("error", "").strip().splitlines()[-1][:300], path=err.get("name")))
    write_manifest(dump, {
        "schema": SCHEMA,
        "tool": {"name": "rpa2src", "version": __version__},
        "input": {"path": str(game.input_path.resolve()), "title": game.title},
        "payload": {"renpy": result.renpy, "python": result.python,
                    "scripts": result.scripts, "files": result.files,
                    "errors": len(result.errors), "seconds": payload.get("seconds")},
        "files": [],
    })
