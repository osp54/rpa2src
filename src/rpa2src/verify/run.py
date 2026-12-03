"""verify: recompile a converted project with the SDK and compare ASTs (DESIGN §5.9).

⚠ Compiling runs the game's init code. Callers must have the user's consent.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from rpa2src import diagnostics as dg
from rpa2src import events as ev
from rpa2src.errors import InputError
from rpa2src.kinds import kind_of
from rpa2src.pipeline.output import MANIFEST, META_DIR
from rpa2src.verify.astdiff import compare
from rpa2src.verify.sdk import Sdk, compile_project

FileStatus = Literal["identical", "equivalent", "differs", "failed", "skipped"]
MANIFEST_SCHEMA = "rpa2src.manifest/1"
SCHEMA = "rpa2src.verify/1"
_SOURCE_KINDS = ("decompiled", "original-source")
_COMPILED = (".rpyc", ".rpymc")
_LINKABLE = ("image", "audio", "video", "font")


@dataclass
class FileResult:
    path: str                      # project-relative, e.g. game/script.rpy
    logical: str | None
    kind: str
    status: FileStatus
    where: str | None = None       # first difference, e.g. stmts[3].block[1].what
    original: str | None = None
    recompiled: str | None = None
    reason: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class VerifyResult:
    sdk: Sdk
    against: str
    files: list[FileResult] = field(default_factory=list)
    diagnostics: list[dg.Diagnostic] = field(default_factory=list)
    workdir: Path | None = None

    def count(self, status: str) -> int:
        return sum(1 for f in self.files if f.status == status)

    @property
    def ok(self) -> bool:
        return all(f.status in ("identical", "equivalent", "skipped") for f in self.files)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "sdk": {"path": str(self.sdk.root), "version": self.sdk.text},
            "against": self.against,
            "summary": {s: self.count(s) for s in
                        ("identical", "equivalent", "differs", "failed", "skipped")},
            "files": [f.to_json() for f in self.files],
            "diagnostics": [d.to_json() for d in self.diagnostics],
        }


def read_manifest(project: Path) -> dict[str, Any]:
    p = project / META_DIR / MANIFEST
    try:
        manifest = json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        raise InputError(f"{project} has no readable {META_DIR}/{MANIFEST}", code="IN050",
                         hint="verify works on projects made by `rpa2src convert`") from None
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        raise InputError(f"{project} was not made by `rpa2src convert`", code="IN050")
    return manifest


# ------------------------------------------------------------------------------------------
# Where the original compiled scripts come from


Originals = Callable[[dict[str, Any]], bytes | None]


def _from_game(against: Path, manifest: dict[str, Any]) -> Originals:
    from rpa2src.api import open_game
    from rpa2src.vfs.overlay import mount
    from rpa2src.vfs.reader import open_entry

    game = open_game(against, try_harder=True)
    force = str(manifest.get("scan", {}).get("config", {}).get("config.force_archives", ""))
    vfs = game.vfs
    if force.strip() == "True" and game.layout.game_dir is not None:
        vfs = mount(game.layout.game_dir, force_archives=True, label_root=game.root,
                    try_harder=game.vfs.try_harder)

    def get(rec: dict[str, Any]) -> bytes | None:
        logical = rec.get("logical") or rec.get("origin", {}).get("name")
        entry = vfs.get(logical) if logical else None
        if entry is None:
            return None
        with open_entry(entry) as f:
            data: bytes = f.read()
        return data

    return get


def _from_project(project: Path, names: str) -> Originals:
    def get(rec: dict[str, Any]) -> bytes | None:
        rel: str = rec["path"]  # game/<x>.rpy
        if names == "old-game":
            p = project / "old-game" / (rel.split("/", 1)[1] + "c")
        else:
            p = project / (rel + "c")
        try:
            return p.read_bytes()
        except OSError:
            return None

    return get


def _originals(project: Path, manifest: dict[str, Any], against: Path | None
               ) -> tuple[Originals, str]:
    if against is not None:
        return _from_game(against, manifest), str(against)
    recorded = manifest.get("input", {}).get("path")
    if recorded and Path(recorded).is_absolute() and Path(recorded).exists():
        return _from_game(Path(recorded), manifest), recorded
    names = manifest.get("options", {}).get("names", "off")
    if names in ("old-game", "inplace"):
        where = "old-game/" if names == "old-game" else "game/ (in place)"
        return _from_project(project, names), f"compiled scripts kept in {where}"
    raise InputError("the original game is not available", code="IN051",
                     hint="pass --against PATH to the game the project was converted from")


# ------------------------------------------------------------------------------------------
# Work copy


def _link_or_copy(src: str, dst: str) -> object:
    if kind_of(src) in _LINKABLE:
        try:
            os.link(src, dst)
            return dst
        except OSError:
            pass
    return shutil.copy2(src, dst)


def _work_copy(project: Path, dest: Path) -> None:
    shutil.copytree(project, dest, copy_function=_link_or_copy,
                    ignore=shutil.ignore_patterns(".git", META_DIR, "cache", "saves"))
    game = dest / "game"
    for p in list(game.rglob("*")):
        low = p.name.lower()
        if low.endswith(_COMPILED):
            stem = p.with_name(p.name[:-1])  # .rpyc → .rpy
            if stem.exists() or p.with_name(p.name[: -len(".rpyc")] + "_ren.py").exists():
                p.unlink()
        elif low.endswith(".rpyb") or low in ("errors.txt", "traceback.txt"):
            p.unlink()


# ------------------------------------------------------------------------------------------


def verify_project(
    project: Path,
    sdk: Sdk,
    *,
    against: Path | None = None,
    keep_temp: bool = False,
    timeout: float = 1800,
    sink: ev.EventSink = ev.null_sink,
) -> VerifyResult:
    from rpa2src.decompiler import DecompileOptions, load_rpyc

    project = project.resolve()
    manifest = read_manifest(project)
    originals, against_text = _originals(project, manifest, against)
    result = VerifyResult(sdk, against_text)

    recorded = manifest.get("input", {}).get("renpy", {}).get("version")
    if recorded and sdk.version and recorded != sdk.text:
        result.diagnostics.append(dg.warning(
            "VER025", f"the game was made with Ren'Py {recorded}, the SDK is {sdk.text}",
            hint="differences may come from the compiler, not the decompiler"))

    records = [f for f in manifest.get("files", []) if f.get("kind") in _SOURCE_KINDS
               and str(f.get("path", "")).lower().endswith((".rpy", ".rpym"))]

    workdir = Path(tempfile.mkdtemp(prefix="rpa2src-verify-"))
    result.workdir = workdir
    try:
        work = workdir / "project"
        sink(ev.stage("copy", "start"))
        _work_copy(project, work)
        sink(ev.stage("compile", "start", sdk=sdk.text))
        compile_project(sdk, work, timeout=timeout)
        sink(ev.stage("compare", "start", total=len(records)))
        opts = DecompileOptions()
        for i, rec in enumerate(records, 1):
            result.files.append(_check(rec, originals, work, opts, load_rpyc))
            sink(ev.progress("compare", i, len(records)))
    finally:
        if not keep_temp:
            shutil.rmtree(workdir, ignore_errors=True)
            result.workdir = None
    return result


def _check(rec: dict[str, Any], originals: Originals, work: Path, opts: Any,
           load: Any) -> FileResult:
    path, kind, logical = rec["path"], rec["kind"], rec.get("logical")
    res = FileResult(path, logical, kind, "skipped")
    try:
        original = originals(rec)
    except Exception as e:
        res.reason = f"cannot read the original: {e}"
        return res
    if original is None:
        res.reason = "original compiled script not found"
        return res
    new = work / (path + "c")
    if not new.is_file():
        res.status, res.reason = "failed", "the SDK produced no compiled script"
        return res
    try:
        a = load(original, opts).stmts
        b = load(new.read_bytes(), opts).stmts
    except Exception as e:
        res.status, res.reason = "failed", f"cannot load: {e}"
        return res
    cmp = compare(a, b)
    res.status = cmp.verdict
    res.where, res.original, res.recompiled = cmp.path, cmp.original, cmp.recompiled
    return res
