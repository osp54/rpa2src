from __future__ import annotations

import argparse
import time
from pathlib import Path

from rpa2src import api
from rpa2src import events as ev
from rpa2src.cli.commands import add_selectors, selector_from
from rpa2src.cli.commands._decompile_opts import add_decompile_options, decompile_options
from rpa2src.cli.commands.inject import add_inject_options, confirm, progress_sink
from rpa2src.cli.context import Context
from rpa2src.cli.render import group, human_size
from rpa2src.diagnostics import Level
from rpa2src.errors import InputError
from rpa2src.injection import InjectOptions
from rpa2src.pipeline.convert import ConvertOptions, convert
from rpa2src.pipeline.output import META_DIR
from rpa2src.probe.version import RenpyVersion

NAME = "convert"
HELP = "the full pipeline: game → developer project"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input", help="game folder, game/, .exe/.sh or .app")
    p.add_argument("-o", "--output", type=Path, help="default: <input>-src next to the input")
    p.add_argument("--if-exists", choices=["fail", "resume", "overwrite"], default="fail")
    p.add_argument("--resume", action="store_const", dest="if_exists", const="resume")
    p.add_argument("--scripts", choices=["decompile", "keep-rpyc", "skip"], default="decompile")
    p.add_argument("--assets", choices=["extract", "skip"], default="extract")
    p.add_argument("--prefer-source", choices=["auto", "always", "never"], default="auto")
    p.add_argument("--names", choices=["auto", "old-game", "inplace", "off"], default="auto")
    p.add_argument("--keep-shadowed", action="store_true")
    p.add_argument("--script-version", choices=["keep", "drop"], default="keep")
    p.add_argument("--renpy-version", metavar="X.Y.Z", help="override version detection")
    p.add_argument("--report", choices=["md", "json", "none"], default="md")
    p.add_argument("--git", action="store_true", help="git init + initial commit")
    p.add_argument("--dry-run", action="store_true", help="print the plan and exit")
    p.add_argument("--strict", action="store_true", help="warnings → exit code 3")
    p.add_argument("--reproducible", action="store_true")
    inj = p.add_argument_group("protected games")
    inj.add_argument("--inject", action="store_true",
                     help="run the game once so it hands over what offline cannot read")
    add_inject_options(inj, prefix="inject-")
    inj.add_argument("--yes", action="store_true", help="do not ask before running the game")
    inj.add_argument("--dump", type=Path, metavar="DIR", help="use a dump made by `inject`")
    inj.add_argument("--dump-mode", choices=["fill", "override"], default="fill",
                     help="fill: the dump only replaces what offline could not read")
    inj.add_argument("--no-dump", action="store_true",
                     help="ignore a dump found next to the game")
    py = p.add_argument_group("Python modules shipped only as bytecode (.pyc)")
    py.add_argument("--pyc", choices=["decompile", "keep"], default="decompile",
                    help="decompile them where the source can be proven to match "
                         "(default), or keep the bytecode")
    py.add_argument("--pyc-decompiler", metavar="CMD",
                    help="a program that prints the source of the .pyc it is given "
                         "({} stands for the file), e.g. pycdc")
    py.add_argument("--pyc-python", type=Path, metavar="PATH",
                    help="the Python to check decompiled modules with, or a Ren'Py SDK "
                         "(default: cached SDKs, then pythonX.Y on PATH)")
    add_decompile_options(p)
    add_selectors(p)


def _override_version(game: api.Game, text: str) -> None:
    parts = [int(x) for x in text.split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    v = (parts[0], parts[1], parts[2])
    game.renpy = RenpyVersion(v, 3 if v[0] >= 8 else 2, "high", game.renpy.evidence)


def run(args: argparse.Namespace, ctx: Context) -> int:
    c = ctx.console
    game = api.open_game(args.input, try_harder=args.try_harder)
    if args.renpy_version:
        _override_version(game, args.renpy_version)
    out = args.output or game.layout.sibling("-src")
    opts = ConvertOptions(
        output=out, if_exists=args.if_exists, jobs=ctx.jobs, scripts=args.scripts,
        assets=args.assets, prefer_source=args.prefer_source, names=args.names,
        keep_shadowed=args.keep_shadowed, script_version=args.script_version,
        report=args.report, git=args.git, dry_run=args.dry_run, reproducible=args.reproducible,
        selector=selector_from(args), decompile=decompile_options(args),
        dump=args.dump, dump_mode=args.dump_mode, auto_dump=not args.no_dump,
        pyc=args.pyc, pyc_decompiler=args.pyc_decompiler, pyc_python=args.pyc_python,
    )
    if args.inject:
        if args.dump is not None:
            raise InputError("--inject and --dump cannot be combined", code="IN042")
        confirm(c, game, out / META_DIR / "dump", args.yes or args.dry_run)
        opts.inject = InjectOptions(out / META_DIR / "dump", what=args.inject_what,
                                    include=args.inject_include, timeout=args.inject_timeout,
                                    show_window=args.inject_show_window)
    rv = game.renpy
    c.message(f"{c.bold('rpa2src')} · {game.title} · Ren'Py {rv.text} "
              f"(py{rv.python or '?'}, {rv.confidence} confidence) · {game.platform}")
    c.message(f"Output: {out}")
    c.message()
    t0 = time.monotonic()

    working = c.event_sink("Working")
    inject_progress = progress_sink(c)

    def sink(e: ev.Event) -> None:
        if e.type.startswith("inject.") or e.data.get("stage") in ("launch", "wait"):
            inject_progress(e)
        else:
            working(e)

    res = convert(game, opts, sink)

    if args.dry_run:
        if c.json_mode:
            sink(ev.Event("plan", {"jobs": res.plan, "skipped": res.skipped}))
        else:
            for j in res.plan:
                c.data(f"{j['job']:<10} {j['logical']}" + (f"  →  {j['path']}"
                                                         if "path" in j else ""))
            c.message(f"\n{len(res.plan)} jobs, {len(res.skipped)} skipped")
        return 0

    ctx.console.log_diagnostics(res.diagnostics)
    warnings = [d for d in res.diagnostics if d.level != Level.INFO]
    partial = res.status == "partial" or (args.strict and bool(warnings))
    code = 3 if partial else 0
    if c.json_mode:
        for d in res.diagnostics:
            sink(ev.diag(d))
        sink(ev.summary(
            status=res.status, exit_code=code,
            written=res.count("written"), fallback=res.count("fallback"),
            failed=res.count("failed"), skipped=len(res.skipped), output=str(out)))
        return code

    ok, warn = c.green("✓"), c.yellow("!")
    dec, orig = res.count("written", "decompiled"), res.count("written", "original-source")
    fb = res.count("fallback")
    assets = res.count("written", "asset")
    abytes = sum(f.get("size", 0) for f in res.files if f.get("kind") == "asset")
    t = res.timings
    c.message(f"  {ok} Scan        {len(res.scan.get('sl_displayables', []))} custom displayables"
              f" · {len(res.scan.get('custom_loaders', [])) or 'no'} custom loaders"
              f"   {t.get('scan', 0):.1f}s")
    kept = res.count("written", "compiled")
    parts = [f"{dec} decompiled"] if dec or not (orig or kept) else []
    parts += [f"{orig} original"] if orig else []
    parts += [f"{kept} kept compiled"] if kept else []
    parts += [f"{fb} fallback"] if fb else []
    c.message(f"  {warn if fb else ok} Scripts     {' · '.join(parts)}"
              f"   {t.get('decompile', 0):.1f}s")
    c.message(f"  {ok} Assets      {group(assets)} files · {human_size(abytes)}"
              f"   {t.get('assets', 0):.1f}s")
    if "python" in t:
        pyd = res.count("written", "decompiled-python")
        left = sum(1 for f in res.files if "pyc" in f)
        c.message(f"  {warn if left else ok} Python      {pyd} decompiled"
                  + (f" · {left} kept as bytecode" if left else "")
                  + f"   {t['python']:.1f}s")
    c.message(f"  {ok} Assemble    manifest · report · .gitignore")
    c.message()
    c.message(f"Done in {time.monotonic() - t0:.1f}s"
              + (f" with {len(warnings)} warning(s)." if warnings else "."))
    for d in warnings[:20]:
        c.message("  " + d.format())
    if len(warnings) > 20:
        c.message(f"  … {len(warnings) - 20} more in the report")
    c.message()
    if rv.version:
        c.message(f"Next:   open {out} in Ren'Py SDK {rv.text}")
    if args.report != "none":
        c.message(f"Report: {out / '.rpa2src' / ('report.' + args.report)}")
    return code
