from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rpa2src import api
from rpa2src.cli.commands._decompile_opts import add_decompile_options, decompile_options
from rpa2src.cli.context import Context
from rpa2src.diagnostics import Level
from rpa2src.errors import InputError, Rpa2SrcError
from rpa2src.pipeline import scripts as sj
from rpa2src.pipeline.output import atomic_writer
from rpa2src.vfs.safepath import resolve_inside, sanitize

NAME = "decompile"
HELP = "decompile .rpyc/.rpymc files to .rpy/.rpym"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("inputs", nargs="+", metavar="input",
                   help=".rpyc files, folders with them, or a game (needs -o)")
    p.add_argument("-o", "--output", type=Path)
    p.add_argument("--if-exists", choices=["fail", "overwrite"], default="fail")
    p.add_argument("--stdout", action="store_true", help="write a single result to stdout")
    p.add_argument("--translate", metavar="LANG",
                   help="substitute dialogue with the translation from tl/LANG")
    p.add_argument("--renpy-version", metavar="X.Y.Z",
                   help="the Ren'Py the output is for (default: detected from a game input)")
    add_decompile_options(p)


def _collect(inputs: list[str], output: Path | None, try_harder: bool = False,
             versions: list[tuple[int, int, int]] | None = None,
             ) -> list[tuple[str, bytes, Path | None]]:
    """(display name, data, default target) for every compiled script to decompile."""
    items: list[tuple[str, bytes, Path | None]] = []
    for raw in inputs:
        p = Path(raw).expanduser()
        if p.is_file() and p.suffix.lower() in (".rpyc", ".rpymc"):
            items.append((str(p), p.read_bytes(), p.with_suffix(p.suffix[:-1])))
            continue
        if p.is_dir() and not (p / "game").is_dir() and p.name != "game":
            files = sorted(q for q in p.rglob("*") if q.suffix.lower() in (".rpyc", ".rpymc"))
            if files:
                items += [(str(q), q.read_bytes(), q.with_suffix(q.suffix[:-1])) for q in files]
                continue
        game = api.open_game(p, try_harder=try_harder)
        if versions is not None and game.renpy.version is not None:
            versions.append(game.renpy.version)
        if output is None:
            raise InputError("decompiling a whole game needs -o DIR", code="IN031")
        for e in game.vfs.walk():
            if e.logical.lower().endswith((".rpyc", ".rpymc")) and not e.logical.startswith(
                    ("saves/", "cache/")):
                with game.vfs.open(e.logical) as f:
                    items.append((e.logical, f.read(), None))
    return items


def _siblings(inputs: list[str], seen: set[str]) -> list[bytes]:
    """Other compiled scripts next to file inputs: they may register screen statements."""
    out: list[bytes] = []
    for raw in inputs:
        p = Path(raw).expanduser()
        if not p.is_file():
            continue
        for q in sorted(p.parent.iterdir()):
            if q.suffix.lower() in (".rpyc", ".rpymc") and str(q) not in seen:
                seen.add(str(q))
                out.append(q.read_bytes())
    return out


def _prescan(items: list[tuple[str, bytes, Path | None]], extra: list[bytes],
             opts: dict[str, object]) -> dict[str, tuple[str, str]]:
    """Custom screen statements registered anywhere in the inputs (DESIGN §5.5)."""
    found: dict[str, tuple[str, str]] = {}
    for name, data in [*((n, d) for n, d, _ in items), *(("", d) for d in extra)]:
        so = sj.scan_job(name, data, opts)
        if so.ok:
            found.update(so.sl_displayables)
    return found


def run(args: argparse.Namespace, ctx: Context) -> int:
    c = ctx.console
    detected: list[tuple[int, int, int]] = []
    items = _collect(args.inputs, args.output, args.try_harder, detected)
    if args.stdout and len(items) != 1:
        raise InputError("--stdout needs exactly one script", code="IN032")
    opts = decompile_options(args)
    if args.renpy_version:
        from rpa2src.verify.sdk import parse_version

        opts["renpy_version"] = parse_version(args.renpy_version)
    elif detected:
        opts["renpy_version"] = min(detected)
    explicit = dict(opts.get("sl_custom_names") or {})
    extra = _siblings(args.inputs, {name for name, _, _ in items})
    from rpa2src import plugins

    opts["sl_custom_names"] = {**_prescan(items, extra, opts),
                               **plugins.registry().sl_displayables, **explicit}
    failed = 0
    for name, data, default_target in items:
        res = sj.decompile_job(name, data, opts)
        ctx.console.log_diagnostics(res.diagnostics)
        for d in res.diagnostics:
            if d.level is not Level.INFO or c.verbose:
                c.message("  " + d.format())
        if not res.ok or res.text is None:
            failed += 1
            continue
        if args.stdout:
            sys.stdout.write(res.text)
            continue
        if args.output is not None:
            rel = sj.output_path_for(Path(name).name if default_target else name,
                                     res.source_filename)
            target = resolve_inside(args.output, sanitize(rel)[0])
        else:
            assert default_target is not None
            target = default_target
        if target.exists() and args.if_exists == "fail":
            c.error(f"{target} exists", "use --if-exists overwrite")
            failed += 1
            continue
        with atomic_writer(target) as f:
            f.write(res.text.encode("utf-8"))
        c.message(f"  {c.green('✓')} {name} → {target}")
    if failed:
        c.message(f"{failed} of {len(items)} failed")
    if failed == len(items):
        raise Rpa2SrcError("nothing was decompiled", code="DEC000")
    return 3 if failed else 0
