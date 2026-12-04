"""`convert`: game → developer project (DESIGN §5.2, §5.7, §5.8).

Stages: Scan (cheap AST pass) → Plan → Execute (assets: threads, scripts: processes)
→ Assemble (old-game/, .gitignore, manifest, report).
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Executor, Future, ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from rpa2src import __version__, plugins
from rpa2src import diagnostics as dg
from rpa2src import events as ev
from rpa2src.api import Game
from rpa2src.errors import InputError, Rpa2SrcError
from rpa2src.formats.rpyc import read_container
from rpa2src.kinds import signature_mismatch
from rpa2src.pipeline import scripts as sj
from rpa2src.pipeline.output import (
    META_DIR,
    IfExists,
    atomic_writer,
    copy_stream,
    prepare_output,
    write_manifest,
)
from rpa2src.pipeline.select import Selector
from rpa2src.vfs.entry import Entry, lookup_key
from rpa2src.vfs.overlay import GameVFS, mount
from rpa2src.vfs.reader import open_entry
from rpa2src.vfs.safepath import resolve_inside, sanitize
from rpa2src.vfs.sources.dump import DumpSource, dump_input, is_dump

if TYPE_CHECKING:
    from rpa2src.injection import InjectOptions

SCHEMA = "rpa2src.manifest/1"
Names = Literal["auto", "old-game", "inplace", "off"]

SCRIPT_EXTS = (".rpyc", ".rpymc")
SOURCE_EXTS = (".rpy", ".rpym")
SKIP_PREFIXES = {"saves/": "personal-data", "cache/": "cache"}
SKIP_SUFFIXES = {".rpyb": "cache", ".rpa2src-tmp": "temp"}

GITIGNORE = """\
# Ren'Py build and runtime artifacts
*.rpyc
*.rpymc
*.rpyb
*.bak
game/cache/
game/saves/
log.txt
errors.txt
traceback.txt
files.txt
.rpa2src/dump/
"""


@dataclass
class ConvertOptions:
    output: Path
    if_exists: IfExists = "fail"
    jobs: int = 4
    scripts: Literal["decompile", "keep-rpyc", "skip"] = "decompile"
    assets: Literal["extract", "skip"] = "extract"
    prefer_source: Literal["auto", "always", "never"] = "auto"
    names: Names = "auto"
    keep_shadowed: bool = False
    script_version: Literal["keep", "drop"] = "keep"
    report: Literal["md", "json", "none"] = "md"
    git: bool = False
    dry_run: bool = False
    reproducible: bool = False
    selector: Selector = field(default_factory=Selector)
    decompile: dict[str, Any] = field(default_factory=dict)  # DecompileOptions fields
    executor_factory: Callable[[int], Executor] | None = None  # tests: in-process pool
    dump: Path | None = None            # a dump made by `inject`
    dump_mode: Literal["fill", "override"] = "fill"
    auto_dump: bool = True              # pick up <input>-dump next to the game
    inject: InjectOptions | None = None  # run the game first (its output is ignored)
    pyc: Literal["decompile", "keep"] = "decompile"  # game modules shipped as bytecode
    pyc_decompiler: str | None = None   # a command that prints a .pyc's source
    pyc_python: Path | None = None      # the Python to verify with (or an SDK folder)


@dataclass
class ConvertResult:
    output: Path
    files: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    shadowed: list[dict[str, Any]] = field(default_factory=list)
    diagnostics: list[dg.Diagnostic] = field(default_factory=list)
    plan: list[dict[str, Any]] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    scan: dict[str, Any] = field(default_factory=dict)
    dump: dict[str, Any] | None = None

    def count(self, status: str, kind: str | None = None) -> int:
        return sum(1 for f in self.files
                   if f["status"] == status and (kind is None or f.get("kind") == kind))

    @property
    def status(self) -> str:
        bad = any(f["status"] in ("fallback", "failed") for f in self.files)
        return "partial" if bad else "ok"


# ------------------------------------------------------------------------------------------
# Plan


@dataclass
class _Plan:
    assets: list[tuple[Entry, str]] = field(default_factory=list)         # entry, rel under game/
    scripts: list[Entry] = field(default_factory=list)                    # compiled scripts
    sources: dict[str, Entry] = field(default_factory=dict)               # key(rpyc) -> .rpy entry
    loose_sources: list[tuple[Entry, str]] = field(default_factory=list)  # .rpy without .rpyc
    skipped: list[dict[str, Any]] = field(default_factory=list)


def _skip_reason(e: Entry, opts: ConvertOptions) -> str | None:
    low = e.logical.lower()
    for prefix, reason in SKIP_PREFIXES.items():
        if low.startswith(prefix):
            return reason
    for suffix, reason in SKIP_SUFFIXES.items():
        if low.endswith(suffix):
            return reason
    if opts.script_version == "drop" and low == "script_version.txt":
        return "script-version-dropped"
    if not opts.selector.matches(e):
        return "not-selected"
    return None


def make_plan(vfs: GameVFS, opts: ConvertOptions) -> _Plan:
    plan = _Plan()
    entries = list(vfs.walk())
    compiled = {e.key for e in entries if e.logical.lower().endswith(SCRIPT_EXTS)}
    for e in entries:
        reason = _skip_reason(e, opts)
        if reason:
            plan.skipped.append({"logical": e.logical, "reason": reason})
            continue
        low = e.logical.lower()
        if low.endswith(SCRIPT_EXTS):
            if opts.scripts == "skip":
                plan.skipped.append({"logical": e.logical, "reason": "scripts-skipped"})
            else:
                plan.scripts.append(e)
        elif low.endswith(SOURCE_EXTS) or low.endswith("_ren.py"):
            rpyc = (low[:-7] + ".rpyc") if low.endswith("_ren.py") else low + "c"
            if lookup_key(rpyc) in compiled:
                plan.sources[lookup_key(rpyc)] = e
            else:
                plan.loose_sources.append((e, sanitize(e.logical)[0]))
        elif opts.assets == "extract":
            plan.assets.append((e, sanitize(e.logical)[0]))
        else:
            plan.skipped.append({"logical": e.logical, "reason": "assets-skipped"})
    # a source whose .rpyc was skipped or not selected is copied as it is
    kept = {e.key for e in plan.scripts}
    for key in [k for k in plan.sources if k not in kept]:
        e = plan.sources.pop(key)
        plan.loose_sources.append((e, sanitize(e.logical)[0]))
    return plan


# ------------------------------------------------------------------------------------------
# Helpers


def _read(e: Entry) -> bytes:
    with open_entry(e) as f:
        return f.read()


def _names_policy(game: Game, names: Names) -> Names:
    if names != "auto":
        return names
    v = game.renpy.version
    # old-game/ is read by Script.load_file in current engines; older engines merge
    # names only from the .rpyc next to the source.
    return "old-game" if v is None or v >= (7, 4, 0) else "inplace"


def _make_executor(opts: ConvertOptions) -> Executor:
    if opts.executor_factory is not None:
        return opts.executor_factory(opts.jobs)
    from rpa2src import plugins

    return ProcessPoolExecutor(max_workers=max(1, opts.jobs), **plugins.executor_args())


def _md5_of(data: bytes) -> bytes | None:
    try:
        return read_container(data).md5
    except Rpa2SrcError:
        return None


def _origin(e: Entry) -> dict[str, str]:
    return {"source": e.source_id, "name": e.raw_name}


def _write_text(target: Path, text: str) -> tuple[int, str]:
    import hashlib

    data = text.encode("utf-8")
    with atomic_writer(target) as f:
        f.write(data)
    return len(data), hashlib.sha256(data).hexdigest()


def _write_bytes(target: Path, data: bytes) -> tuple[int, str]:
    import hashlib

    with atomic_writer(target) as f:
        f.write(data)
    return len(data), hashlib.sha256(data).hexdigest()


class _Paths:
    """Allocates unique output paths (case-insensitive) inside the project."""

    def __init__(self) -> None:
        self.used: dict[str, str] = {}

    def claim(self, rel: str, owner: str) -> tuple[str, bool]:
        key = rel.lower()
        if key not in self.used:
            self.used[key] = owner
            return rel, False
        stem, dot, ext = rel.rpartition(".")
        if not dot:
            stem, ext = rel, ""
        n = 2
        while True:
            cand = f"{stem}_{n}.{ext}" if ext else f"{stem}_{n}"
            if cand.lower() not in self.used:
                self.used[cand.lower()] = owner
                return cand, True
            n += 1


def _swap_scripts(plan: _Plan, vfs: GameVFS, dump: dict[str, Entry], keys: set[str]) -> None:
    for i, e in enumerate(plan.scripts):
        if e.key in keys:
            plan.scripts[i] = dump[e.key]
            vfs.prefer(dump[e.key])


def _swap_assets(plan: _Plan, vfs: GameVFS, dump: dict[str, Entry],
                 result: ConvertResult) -> None:
    """Fill mode: the dump's copy wins where the offline bytes look encrypted."""
    for i, (e, rel) in enumerate(plan.assets):
        d = dump.get(e.key)
        if d is None or d is e:
            continue
        try:
            with open_entry(e) as f:
                head = f.read(16)
        except Exception:
            head = b""
        if not head or signature_mismatch(e.logical, head):
            plan.assets[i] = (d, rel)
            vfs.prefer(d)


def _resolve_dump(game: Game, opts: ConvertOptions, result: ConvertResult,
                  sink: ev.EventSink) -> Path | None:
    if opts.inject is not None:
        if opts.dry_run:
            result.diagnostics.append(dg.info("INJ032", "dry run: the game is not launched"))
            return None
        from rpa2src.injection import inject

        iopts = dataclasses.replace(opts.inject, output=opts.output / META_DIR / "dump",
                                    if_exists="overwrite")
        ires = inject(game, iopts, sink)
        result.diagnostics += ires.diagnostics
        result.diagnostics.append(dg.info(
            "INJ030", f"the game handed over {ires.scripts} scripts and {ires.files} files"))
        return iopts.output
    if opts.dump is not None:
        if not is_dump(opts.dump):
            raise InputError(f"{opts.dump} is not a finished rpa2src dump", code="INJ040",
                             hint="make one with `rpa2src inject`")
        return opts.dump
    if opts.auto_dump:
        candidate = game.layout.sibling("-dump")
        if is_dump(candidate) and dump_input(candidate) == str(game.input_path.resolve()):
            result.diagnostics.append(dg.info(
                "INJ030", f"using the dump {candidate}", hint="--no-dump ignores it"))
            return candidate
    return None


# ------------------------------------------------------------------------------------------
# Main entry point


def convert(game: Game, opts: ConvertOptions, sink: ev.EventSink = ev.null_sink) -> ConvertResult:
    if game.layout.kind != "game" or game.layout.game_dir is None:
        raise InputError("convert needs a game folder, not single files", code="IN003")
    if not game.renpy.supported:
        raise InputError(
            f"Ren'Py {game.renpy.text} is older than 6.18 and is not supported", code="VER010",
            hint="unrpyc's `legacy` branch supports such old games",
        )
    out = opts.output
    result = ConvertResult(out)
    if not opts.dry_run:
        prepare_output(out, opts.if_exists, input_root=game.input_path, schema=SCHEMA)
    result.diagnostics += game.vfs.diagnostics
    dump_dir = _resolve_dump(game, opts, result, sink)
    vfs = game.vfs
    dump: dict[str, Entry] = {}
    if dump_dir is not None:
        # a fresh mount, so the caller's game.vfs is left as it was
        vfs = mount(game.layout.game_dir, label_root=game.root, try_harder=game.vfs.try_harder)
        dump = vfs.apply_dump(DumpSource(dump_dir).entries(),
                              override=opts.dump_mode == "override")
        result.dump = {"path": str(dump_dir), "mode": opts.dump_mode, "entries": len(dump)}
    if game.renpy.confidence in ("low", "none"):
        result.diagnostics.append(dg.warning(
            "VER002", "Ren'Py version could not be determined reliably",
            hint="pass --renpy-version if you know it"))

    dec_opts = dict(opts.decompile)
    if game.renpy.version is not None:
        dec_opts.setdefault("renpy_version", game.renpy.version)
    plan = make_plan(vfs, opts)

    # -- Scan --------------------------------------------------------------------------
    t0 = time.monotonic()
    sink(ev.stage("scan", "start", total=len(plan.scripts)))
    scans: dict[str, sj.ScanOutcome] = {}
    script_bytes: dict[str, bytes] = {}
    if plan.scripts and opts.scripts == "decompile":
        with _make_executor(opts) as pool:
            futs: list[Future[sj.ScanOutcome]] = []
            for e in plan.scripts:
                data = _read(e)
                script_bytes[e.key] = data
                futs.append(pool.submit(sj.scan_job, e.logical, data, dec_opts))
            for i, (e, sfut) in enumerate(zip(plan.scripts, futs, strict=True), 1):
                try:
                    so = sfut.result()
                except Exception as exc:  # worker died or result not transferable
                    so = sj.ScanOutcome(e.logical, False, diagnostics=[
                        dg.error("DEC001", f"scan failed: {exc!r}", path=e.logical)])
                scans[lookup_key(so.logical)] = so
                sink(ev.progress("scan", i, len(futs)))
    else:
        for e in plan.scripts:
            script_bytes[e.key] = _read(e)

    substituted: set[str] = set()
    if dump and opts.scripts == "decompile":
        for e in plan.scripts:
            alt = dump.get(e.key)
            first = scans.get(e.key)
            if alt is None or alt is e or first is None or first.ok:
                continue
            data = _read(alt)
            new = sj.scan_job(alt.logical, data, dec_opts)
            if new.ok:
                substituted.add(e.key)
                script_bytes[e.key] = data
                scans[e.key] = new
                result.diagnostics.append(dg.info(
                    "INJ031", "unreadable offline; the game's own copy from the dump is used",
                    path=e.logical))
    _swap_scripts(plan, vfs, dump, substituted)

    sl_custom: dict[str, tuple[str, str]] = {}
    config_settings: dict[str, str] = {}
    loaders: list[str] = []
    for so in scans.values():
        sl_custom.update(so.sl_displayables)
        config_settings.update(so.config_settings)
        loaders += so.uses_custom_loader
    for name in loaders:
        if dump:
            result.diagnostics.append(dg.info(
                "ARC040", f"game uses a custom loader: {name} (the dump covers it)"))
        else:
            result.diagnostics.append(dg.warning(
                "ARC040", f"game uses a custom loader: {name}",
                hint="files it decrypts at runtime may be unreadable offline; see --inject"))
    result.scan = {"sl_displayables": sorted(sl_custom), "config": config_settings,
                   "custom_loaders": loaders}
    sl_custom.update(plugins.registry().sl_displayables)
    sl_custom.update(dec_opts.get("sl_custom_names", {}))  # explicit flags win
    dec_opts["sl_custom_names"] = sl_custom
    result.timings["scan"] = time.monotonic() - t0
    sink(ev.stage("scan", "done", seconds=round(result.timings["scan"], 3)))

    # config.force_archives flips the overlay; remount and replan.
    if config_settings.get("config.force_archives", "").strip() == "True":
        result.diagnostics.append(dg.info("VFS020", "config.force_archives is set; "
                                          "archives take precedence over loose files"))
        vfs = mount(game.layout.game_dir, force_archives=True, label_root=game.root,
                    try_harder=game.vfs.try_harder)
        if dump_dir is not None:
            dump = vfs.apply_dump(DumpSource(dump_dir).entries(),
                                  override=opts.dump_mode == "override")
        before = {e.key: e for e in plan.scripts}
        plan = make_plan(vfs, opts)
        _swap_scripts(plan, vfs, dump, substituted)
        # scripts whose winner changed: read (and scan) the copy the game will load
        for e in plan.scripts:
            if e.key in substituted or before.get(e.key) == e:
                continue
            script_bytes[e.key] = _read(e)
            if opts.scripts == "decompile":
                scans[e.key] = sj.scan_job(e.logical, script_bytes[e.key], dec_opts)
    if dump:
        _swap_assets(plan, vfs, dump, result)

    result.skipped = plan.skipped
    result.shadowed = [
        {"logical": s.loser.logical, "loser": s.loser.source_id, "winner": s.winner.source_id}
        for s in vfs.shadowed
    ]

    names = _names_policy(game, opts.names)
    paths = _Paths()
    game_out = out / "game"

    if opts.dry_run:
        result.plan = (
            [{"job": "extract", "logical": e.logical, "path": "game/" + r}
             for e, r in plan.assets]
            + [{"job": opts.scripts, "logical": e.logical} for e in plan.scripts]
            + [{"job": "copy", "logical": e.logical, "path": "game/" + r}
               for e, r in plan.loose_sources]
        )
        return result

    out.mkdir(parents=True, exist_ok=True)

    # -- Scripts -------------------------------------------------------------------------
    t0 = time.monotonic()
    sink(ev.stage("decompile", "start", total=len(plan.scripts)))
    outcomes: dict[str, sj.DecompileOutcome] = {}
    if plan.scripts and opts.scripts == "decompile":
        todo = [e for e in plan.scripts if scans.get(e.key) is None or scans[e.key].ok]
        with _make_executor(opts) as pool:
            dfuts = {
                e.key: pool.submit(sj.decompile_job, e.logical, script_bytes[e.key], dec_opts)
                for e in todo
            }
            for i, (k, dfut) in enumerate(dfuts.items(), 1):
                try:
                    outcomes[k] = dfut.result()
                except Exception as exc:
                    logical = next(e.logical for e in todo if e.key == k)
                    outcomes[k] = sj.DecompileOutcome(logical, False, diagnostics=[
                        dg.error("DEC001", f"decompile failed: {exc!r}", path=logical)])
                sink(ev.progress("decompile", i, len(dfuts)))

    for e in plan.scripts:
        data = script_bytes[e.key]
        scan_o = scans.get(e.key)
        out_o = outcomes.get(e.key)
        diags: list[dg.Diagnostic] = []
        if scan_o:
            diags += scan_o.diagnostics
        if out_o:
            diags += out_o.diagnostics
        src_name = (out_o.source_filename if out_o else None) or (
            scan_o.source_filename if scan_o else None)
        record: dict[str, Any] = {"logical": e.logical, "origin": _origin(e)}
        original = plan.sources.get(e.key)
        original_bytes = _read(original) if original is not None else None
        use_original = False
        if original_bytes is not None and opts.scripts == "decompile":
            if opts.prefer_source == "always":
                use_original = True
            elif opts.prefer_source == "auto":
                use_original = sj.source_matches(original_bytes, _md5_of(data))
        decompiled = out_o is not None and out_o.ok and out_o.text is not None

        rel_src = ""
        if opts.scripts == "decompile" and (use_original or decompiled):
            rel_src, renamed = paths.claim(
                sanitize(sj.output_path_for(e.logical, src_name))[0], e.logical)
            if renamed:
                diags.append(dg.warning("DEC005", "another script already uses this path; "
                                        f"written as {rel_src}", path=e.logical))

        if opts.scripts == "keep-rpyc":
            rel = paths.claim(sanitize(e.logical)[0], e.logical)[0]
            size, sha = _write_bytes(resolve_inside(game_out, rel), data)
            record |= {"path": f"game/{rel}", "status": "written", "kind": "compiled",
                       "size": size, "sha256": sha}
            if original is not None and original_bytes is not None:
                orel = paths.claim(sanitize(original.logical)[0], original.logical)[0]
                osize, osha = _write_bytes(resolve_inside(game_out, orel), original_bytes)
                result.files.append({"path": f"game/{orel}", "status": "written",
                                     "kind": "original-source", "size": osize, "sha256": osha,
                                     "origin": _origin(original), "diagnostics": []})
        elif use_original and original_bytes is not None:
            size, sha = _write_bytes(resolve_inside(game_out, rel_src), original_bytes)
            record |= {"path": f"game/{rel_src}", "status": "written", "kind": "original-source",
                       "size": size, "sha256": sha}
        elif decompiled and out_o is not None and out_o.text is not None:
            size, sha = _write_text(resolve_inside(game_out, rel_src), out_o.text)
            record |= {"path": f"game/{rel_src}", "status": "written", "kind": "decompiled",
                       "size": size, "sha256": sha}
            if original is not None and original_bytes is not None:
                stale_rel = sanitize(original.logical)[0]
                _write_bytes(resolve_inside(out / META_DIR / "stale-sources", stale_rel),
                             original_bytes)
                diags.append(dg.info(
                    "PRJ010", "source shipped with the game does not match the compiled script "
                    "(or could not be verified); kept in .rpa2src/stale-sources/",
                    path=original.logical))
        else:
            # Fallback: keep the original compiled file so the project still runs.
            rel = paths.claim(sanitize(e.logical)[0], e.logical)[0]
            size, sha = _write_bytes(resolve_inside(game_out, rel), data)
            record |= {"path": f"game/{rel}", "status": "fallback", "kind": "compiled",
                       "size": size, "sha256": sha}
            if original is not None and original_bytes is not None:
                stale_rel = sanitize(original.logical)[0]
                _write_bytes(resolve_inside(out / META_DIR / "stale-sources", stale_rel),
                             original_bytes)

        # Statement names for save compatibility (DESIGN D6).
        names_record: dict[str, Any] | None = None
        if record["status"] == "written" and record["kind"] != "compiled" and names != "off":
            base = rel_src + "c"
            if names == "old-game":
                npath = f"old-game/{base}"
                tgt = resolve_inside(out / "old-game", base)
            else:
                nrel = paths.claim(base, e.logical)[0]
                npath = f"game/{nrel}"
                tgt = resolve_inside(game_out, nrel)
            nsize, nsha = _write_bytes(tgt, data)
            names_record = {"path": npath, "status": "written", "kind": "names", "size": nsize,
                            "sha256": nsha, "origin": _origin(e), "diagnostics": []}
        record["diagnostics"] = [d.code for d in diags]
        result.diagnostics += diags
        result.files.append(record)
        if names_record is not None:
            result.files.append(names_record)
        sink(ev.item("decompile", record["path"], record["status"]))
    result.timings["decompile"] = time.monotonic() - t0
    sink(ev.stage("decompile", "done", seconds=round(result.timings["decompile"], 3)))

    # -- Assets & loose sources ---------------------------------------------------------
    t0 = time.monotonic()
    jobs = [(e, paths.claim(rel, e.logical)) for e, rel in [*plan.assets, *plan.loose_sources]]
    total_bytes = sum(e.size for e, _ in jobs)
    sink(ev.stage("assets", "start", total=len(jobs), bytes_total=total_bytes))

    decoders = plugins.registry().asset_decoders

    def copy(e: Entry, rel: str) -> dict[str, Any]:
        target = resolve_inside(game_out, rel)
        with open_entry(e) as src:
            size, sha = copy_stream(src, target)
        rec = {"path": f"game/{rel}", "status": "written", "kind": "asset", "size": size,
               "sha256": sha, "origin": _origin(e)}
        with target.open("rb") as f:
            if signature_mismatch(e.logical, f.read(16)):
                rec["diagnostics"] = ["ARC041"]
        if rec.get("diagnostics") and decoders:
            decoded = _decode_asset(e.logical, target.read_bytes(), decoders)
            if decoded is not None:
                plugin, data = decoded
                rec["size"], rec["sha256"] = _write_bytes(target, data)
                rec["decoded_by"] = plugin
                rec["diagnostics"] = ["ARC042"]
        return rec

    done_bytes = 0
    with ThreadPoolExecutor(max_workers=max(1, opts.jobs)) as tpool:
        afuts = [(e, rel, renamed, tpool.submit(copy, e, rel)) for e, (rel, renamed) in jobs]
        for i, (e, rel, renamed, afut) in enumerate(afuts, 1):
            try:
                rec = afut.result()
            except Exception as exc:
                d = dg.error("ARC030", f"cannot extract: {exc}", path=e.logical)
                result.diagnostics.append(d)
                result.files.append({"path": f"game/{rel}", "status": "failed",
                                     "origin": _origin(e), "diagnostics": [d.code]})
                continue
            if renamed or rel != e.logical:
                rec["logical"] = e.logical
                result.diagnostics.append(dg.warning(
                    "VFS003", f"written as game/{rel}", path=e.logical))
            result.files.append(rec)
            done_bytes += rec["size"]
            if i % 64 == 0 or i == len(afuts):
                sink(ev.progress("assets", i, len(afuts), bytes=done_bytes,
                                 bytes_total=total_bytes))

    suspicious = [f["path"] for f in result.files if "ARC041" in f.get("diagnostics", ())]
    if suspicious:
        examples = ", ".join(suspicious[:3]) + (" …" if len(suspicious) > 3 else "")
        result.diagnostics.append(dg.warning(
            "ARC041", f"{len(suspicious)} file(s) do not look like their extension says "
            f"(encrypted?): {examples}",
            hint="the game decrypts them at runtime; --inject lets it hand them over"))

    if opts.keep_shadowed:
        for s in vfs.shadowed:
            sub = sanitize(s.loser.source_id.split(":", 1)[-1])[0]
            tgt = resolve_inside(out / META_DIR / "shadowed" / sub, sanitize(s.loser.logical)[0])
            with open_entry(s.loser) as src:
                copy_stream(src, tgt)
    result.timings["assets"] = time.monotonic() - t0
    sink(ev.stage("assets", "done", seconds=round(result.timings["assets"], 3)))

    decoded = [f for f in result.files if f.get("decoded_by")]
    if decoded:
        result.diagnostics.append(dg.info(
            "ARC042", f"{len(decoded)} file(s) decoded by plugins: "
            + ", ".join(sorted({f["decoded_by"] for f in decoded}))))

    _decompile_python(game, opts, game_out, result, sink)
    _bytecode_shim(game, game_out, result)

    # -- Assemble ------------------------------------------------------------------------
    _assemble(game, opts, result, names)
    if not opts.dry_run:
        _post_process(out, result)
    return result


def _decompile_python(game: Game, opts: ConvertOptions, game_out: Path, result: ConvertResult,
                      sink: ev.EventSink) -> None:
    """Modules shipped only as .pyc: decompile, keep what compiles back to the same code."""
    import tempfile

    from rpa2src import pyc
    from rpa2src.project import bytecode

    if opts.pyc == "keep":
        return
    written = {f["path"][5:]: f for f in result.files
               if f["status"] == "written" and f["path"].startswith("game/")}
    sourceless = bytecode.bytecode_only(written)
    if not sourceless:
        return
    t0 = time.monotonic()
    sink(ev.stage("python", "start", files=len(sourceless)))
    files = [(rel, game_out / rel) for rel in sourceless]
    by_version: dict[pyc.PyVersion | None, list[str]] = {}
    for rel, path in files:
        with path.open("rb") as f:
            by_version.setdefault(pyc.bytecode_version(f.read(4)), []).append(rel)
    backend_list = pyc.backends(opts.pyc_decompiler)
    sdk_roots = pyc.cached_sdks(game.renpy.version)
    interpreters: dict[pyc.PyVersion, pyc.Interpreter] = {}
    for version, rels in sorted(by_version.items(), key=lambda kv: kv[0] or (0, 0)):
        what = f"{len(rels)} Python module(s)"
        if version is None:
            result.diagnostics.append(dg.warning(
                "PYC022", f"{what} are not bytecode of a Python version rpa2src knows: "
                + ", ".join(rels[:3])))
            continue
        vtext = pyc.version_text(version)
        if not any(b.supports(version) for b in backend_list):
            result.diagnostics.append(dg.info(
                "PYC020", f"{what} ship only as Python {vtext} bytecode, and no decompiler "
                "for it is available; they stay bytecode",
                hint="pip install \"rpa2src[pyc]\" (uncompyle6 and depyo), or pass "
                "--pyc-decompiler"))
            continue
        found = pyc.find_interpreter(version, explicit=opts.pyc_python, sdk_roots=sdk_roots)
        if found is None:
            result.diagnostics.append(dg.info(
                "PYC021", f"no Python {vtext} to check decompiled modules with, so {what} "
                "stay bytecode",
                hint="cache the game's Ren'Py SDK (`rpa2src verify --download`) or pass "
                f"--pyc-python with a Python {vtext}"))
            continue
        interpreters[version] = found
    if interpreters:
        with tempfile.TemporaryDirectory(prefix="rpa2src-pyc-") as tmp:
            outcomes = pyc.decompile_all(
                [(rel, path) for rel, path in files if rel not in by_version.get(None, [])],
                interpreters, backend_list, Path(tmp), jobs=opts.jobs,
                progress=lambda done, total: sink(ev.progress("python", done, total)))
        _apply_pyc_outcomes(outcomes, interpreters, written, game_out, result)
    result.timings["python"] = time.monotonic() - t0
    sink(ev.stage("python", "done", seconds=round(result.timings["python"], 3)))


def _apply_pyc_outcomes(outcomes: list[Any], interpreters: dict[Any, Any],
                        written: dict[str, dict[str, Any]], game_out: Path,
                        result: ConvertResult) -> None:
    attempted = [o for o in outcomes if o.version in interpreters]
    good = [o for o in attempted if o.verdict in ("identical", "equivalent")]
    bad = [o for o in attempted if o not in good]
    for o in good:
        rec = written[o.rel]
        rel_py = o.rel[:-1]
        size, sha = _write_text(game_out / rel_py, o.source)
        (game_out / o.rel).unlink(missing_ok=True)
        rec.update({"path": f"game/{rel_py}", "kind": "decompiled-python", "size": size,
                    "sha256": sha, "verdict": o.verdict, "decompiler": o.backend})
    for o in bad:
        info: dict[str, Any] = {"verdict": o.verdict, "decompiler": o.backend,
                                "detail": o.detail}
        if o.source:
            attempt = f"{META_DIR}/pyc/{o.rel[:-1]}"
            _write_text(result.output / attempt, o.source)
            info["attempt"] = attempt
        written[o.rel]["pyc"] = info
    if good:
        identical = sum(o.verdict == "identical" for o in good)
        used = ", ".join(sorted({str(o.backend) for o in good}))
        checked = "; ".join(f"Python {'.'.join(map(str, v))} from {i.origin}"
                            for v, i in sorted(interpreters.items()))
        result.diagnostics.append(dg.info(
            "PYC001", f"{len(good)} of {len(attempted)} Python module(s) decompiled into "
            f"source that compiles back to the same bytecode ({identical} identical, "
            f"{len(good) - identical} equivalent) with {used}; checked with {checked}"))
    if bad:
        examples = ", ".join(o.rel for o in bad[:3]) + (" …" if len(bad) > 3 else "")
        result.diagnostics.append(dg.warning(
            "PYC010", f"{len(bad)} Python module(s) could not be decompiled into source that "
            f"compiles back to the same bytecode, so they stay bytecode: {examples}",
            hint=f"the decompilers' attempts are in {META_DIR}/pyc/, the reasons in the "
            "manifest"))


def _bytecode_shim(game: Game, game_out: Path, result: ConvertResult) -> None:
    """PRJ020: modules shipped only as .pyc need an importer the stock engine lacks."""
    from rpa2src.project import bytecode

    written = [f["path"][5:] for f in result.files
               if f["status"] == "written" and f["path"].startswith("game/")]
    sourceless = bytecode.bytecode_only(written)
    if not sourceless:
        return
    size, sha = _write_text(game_out / bytecode.SHIM_PATH, bytecode.SHIM)
    result.files.append({"path": f"game/{bytecode.SHIM_PATH}", "status": "written",
                         "kind": "generated", "size": size, "sha256": sha})
    examples = ", ".join(sourceless[:3]) + (" …" if len(sourceless) > 3 else "")
    python = f" (Python {game.renpy.python})" if game.renpy.python else ""
    result.diagnostics.append(dg.warning(
        "PRJ020", f"{len(sourceless)} Python module(s) ship only as bytecode, which stock "
        f"Ren'Py does not import: {examples}; added game/{bytecode.SHIM_PATH} to import them",
        hint=f"the bytecode only runs in the SDK of Ren'Py {game.renpy.text}{python}; "
        "--pyc in docs/CLI.md tells how to get source"))


def _decode_asset(logical: str, data: bytes,
                  decoders: list[tuple[str, Any]]) -> tuple[str, bytes] | None:
    for name, decode in decoders:
        try:
            out = decode(logical, data)
        except Exception:
            continue
        if out and not signature_mismatch(logical, out[:16]):
            return name, out
    return None


def _post_process(out: Path, result: ConvertResult) -> None:
    import json

    processors = plugins.registry().post_processors
    if not processors:
        return
    manifest = json.loads((out / META_DIR / "manifest.json").read_text("utf-8"))
    for name, fn in processors:
        try:
            fn(out, manifest)
        except Exception as e:
            result.diagnostics.append(dg.warning(
                "PLG020", f"post-processor of plugin {name} failed: {e!r}"))


def _assemble(game: Game, opts: ConvertOptions, result: ConvertResult, names: Names) -> None:
    out = result.output
    gi = out / ".gitignore"
    if not gi.exists():
        keep = ["!old-game/**"] + [
            "!" + f["path"] for f in result.files
            if f["path"].lower().endswith((".rpyc", ".rpymc"))
        ]
        _write_text(gi, GITIGNORE + "\n# Needed to run the project (see .rpa2src/report.md)\n"
                    + "\n".join(keep) + "\n")
    result.files.sort(key=lambda r: r["path"])
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "tool": {"name": "rpa2src", "version": __version__},
        "input": {
            "path": str(game.input_path.resolve()),
            "title": game.title,
            "platform": game.platform,
            "renpy": game.renpy.to_json(),
        },
        "options": {"names": names, "prefer_source": opts.prefer_source,
                    "scripts": opts.scripts, "assets": opts.assets},
        "scan": result.scan,
        "dump": result.dump,
        "plugins": [p.to_json() for p in plugins.loaded()],
        "files": result.files,
        "skipped": result.skipped,
        "shadowed": result.shadowed,
        "diagnostics": [d.to_json() for d in result.diagnostics],
    }
    if not opts.reproducible:
        manifest["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    else:
        manifest["input"]["path"] = game.input_path.name
    write_manifest(out, manifest)
    if opts.report == "md":
        from rpa2src.project.report import render_markdown

        _write_text(out / META_DIR / "report.md", render_markdown(game, result, names))
    elif opts.report == "json":
        import json

        from rpa2src.project.report import render_json

        _write_text(out / META_DIR / "report.json", json.dumps(
            render_json(game, result, names), ensure_ascii=False, indent=2) + "\n")
    if opts.git:
        _git_init(out, game)


def _git_init(out: Path, game: Game) -> None:
    if (out / ".git").exists():
        return
    env = {**os.environ, "GIT_AUTHOR_NAME": os.environ.get("GIT_AUTHOR_NAME", "rpa2src"),
           "GIT_AUTHOR_EMAIL": os.environ.get("GIT_AUTHOR_EMAIL", "rpa2src@localhost"),
           "GIT_COMMITTER_NAME": os.environ.get("GIT_COMMITTER_NAME", "rpa2src"),
           "GIT_COMMITTER_EMAIL": os.environ.get("GIT_COMMITTER_EMAIL", "rpa2src@localhost")}
    cmds: Iterable[list[str]] = (
        ["git", "init", "-q"],
        ["git", "add", "-A"],
        ["git", "commit", "-q", "-m", f"Imported from {game.title} by rpa2src {__version__}"],
    )
    for cmd in cmds:
        subprocess.run(cmd, cwd=out, env=env, check=True)
