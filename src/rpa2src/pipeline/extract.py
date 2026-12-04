"""`extract`: write VFS entries to disk, streaming, in parallel, atomically."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from rpa2src import __version__
from rpa2src import diagnostics as dg
from rpa2src import events as ev
from rpa2src.pipeline.output import (
    IfExists,
    PreviousRun,
    copy_stream,
    prepare_output,
    write_manifest,
)
from rpa2src.pipeline.select import Selector
from rpa2src.vfs.entry import ArchiveMember, Entry
from rpa2src.vfs.overlay import GameVFS
from rpa2src.vfs.reader import open_entry
from rpa2src.vfs.safepath import resolve_inside, sanitize

if TYPE_CHECKING:
    from rpa2src.api import Game

Layout = Literal["merged", "per-archive"]
SCHEMA = "rpa2src.extract/1"


@dataclass
class ExtractOptions:
    output: Path
    layout: Layout = "merged"
    if_exists: IfExists = "fail"
    jobs: int = 4
    selector: Selector = field(default_factory=Selector)


@dataclass
class ExtractResult:
    output: Path
    written: int = 0
    skipped: int = 0
    failed: int = 0
    bytes: int = 0
    files: list[dict[str, Any]] = field(default_factory=list)
    diagnostics: list[dg.Diagnostic] = field(default_factory=list)

    @property
    def status(self) -> str:
        return "ok" if self.failed == 0 else "partial"


@dataclass(frozen=True)
class _Job:
    entry: Entry
    rel: str            # output path relative to the output dir
    renamed: bool


def _source_dirs(entries: list[Entry]) -> dict[str, str]:
    """A folder per source for ``--layout per-archive``, unique even when archives share
    a name: ``images.rpa``, else ``chapter1/images.rpa``, else ``images.rpa-2``."""
    labels = sorted({e.source_id[4:] for e in entries if e.source_id.startswith("rpa:")})
    base = {lab: sanitize(lab.rsplit("/", 1)[-1])[0] for lab in labels}
    counts: dict[str, int] = {}
    for b in base.values():
        counts[b.lower()] = counts.get(b.lower(), 0) + 1
    dirs: dict[str, str] = {}
    used = {"_loose"}
    for lab in labels:
        name = base[lab]
        if counts[name.lower()] > 1:
            name = sanitize(lab[5:] if lab.startswith("game/") else lab)[0]
        candidate, n = name, 1
        while candidate.lower() in used:
            n += 1
            candidate = f"{name}-{n}"
        used.add(candidate.lower())
        dirs["rpa:" + lab] = candidate
    return dirs


def plan(vfs: GameVFS, opts: ExtractOptions) -> list[_Job]:
    entries: list[Entry]
    entries = list(vfs.walk()) if opts.layout == "merged" else [
        e for e, _ in vfs.all_entries()]
    dirs = _source_dirs(entries) if opts.layout == "per-archive" else {}
    jobs: list[_Job] = []
    for e in entries:
        if not opts.selector.matches(e):
            continue
        rel, renamed = sanitize(e.logical)
        if opts.layout == "per-archive":
            rel = f"{dirs.get(e.source_id, '_loose')}/{rel}"
        jobs.append(_Job(e, rel, renamed))

    # Sequential reads: group by archive, order by offset.
    def order(j: _Job) -> tuple[str, int, str]:
        o = j.entry.origin
        if isinstance(o, ArchiveMember):
            return (str(o.archive), o.segments[0].offset if o.segments else 0, j.rel)
        return ("", 0, j.rel)

    jobs.sort(key=order)
    return jobs


def extract(
    source: Game | GameVFS,
    opts: ExtractOptions,
    *,
    input_root: Path | None = None,
    sink: ev.EventSink = ev.null_sink,
) -> ExtractResult:
    """Write the files of a game (or of a bare VFS) to ``opts.output``.

    ``input_root`` guards against writing into the input; it defaults to the game's root.
    """
    if isinstance(source, GameVFS):
        vfs = source
        if input_root is None:
            raise TypeError("extract(vfs, ...) needs input_root=")
    else:
        vfs = source.vfs
        input_root = input_root or source.root
    prev: PreviousRun | None = prepare_output(
        opts.output, opts.if_exists, input_root=input_root, schema=SCHEMA
    )
    out = opts.output
    out.mkdir(parents=True, exist_ok=True)
    result = ExtractResult(out, diagnostics=list(vfs.diagnostics))
    jobs = plan(vfs, opts)

    # Two entries may map to the same output path after sanitizing / case folding.
    seen: dict[str, _Job] = {}
    unique: list[_Job] = []
    for j in jobs:
        k = j.rel.lower()
        if k in seen:
            result.diagnostics.append(dg.warning(
                "PRJ005", f"output path collision with {seen[k].entry.logical!r}; skipped",
                path=j.entry.logical,
            ))
            result.skipped += 1
            continue
        seen[k] = j
        unique.append(j)

    total_bytes = sum(j.entry.size for j in unique)
    sink(ev.stage("extract", "start", total=len(unique), bytes_total=total_bytes))
    t0 = time.monotonic()

    def run(j: _Job) -> dict[str, Any]:
        target = resolve_inside(out, j.rel)
        if prev and j.rel in prev.done and target.is_file():
            size, sha = prev.done[j.rel]
            if target.stat().st_size == size:
                return {"path": j.rel, "status": "written", "size": size, "sha256": sha,
                        "resumed": True}
        with open_entry(j.entry) as src:
            size, sha = copy_stream(src, target)
        return {"path": j.rel, "status": "written", "size": size, "sha256": sha}

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, opts.jobs)) as pool:
        futures = {pool.submit(run, j): j for j in unique}
        for fut in as_completed(futures):
            j = futures[fut]
            origin = {"source": j.entry.source_id, "name": j.entry.raw_name}
            try:
                rec = fut.result()
            except Exception as e:  # one bad member must not sink the run
                result.failed += 1
                d = dg.error("ARC030", f"cannot extract: {e}", path=j.entry.logical)
                result.diagnostics.append(d)
                sink(ev.diag(d))
                result.files.append({"path": j.rel, "status": "failed", "origin": origin})
                continue
            rec["origin"] = origin
            if j.renamed:
                rec["logical"] = j.entry.logical
            result.files.append(rec)
            result.written += 1
            result.bytes += rec["size"]
            done += 1
            sink(ev.item("extract", j.rel, "written"))
            if done % 64 == 0 or done == len(unique):
                sink(ev.progress("extract", done, len(unique),
                                 bytes=result.bytes, bytes_total=total_bytes))

    for j in unique:
        if j.renamed:
            result.diagnostics.append(dg.warning(
                "VFS003", f"unsafe path renamed to {j.rel!r}", path=j.entry.logical))

    result.files.sort(key=lambda r: r["path"])
    write_manifest(out, {
        "schema": SCHEMA,
        "tool": {"name": "rpa2src", "version": __version__},
        "input": {"path": str(input_root.resolve())},
        "layout": opts.layout,
        "files": result.files,
        "diagnostics": [d.to_json() for d in result.diagnostics],
    })
    sink(ev.stage("extract", "done", seconds=round(time.monotonic() - t0, 3)))
    return result
