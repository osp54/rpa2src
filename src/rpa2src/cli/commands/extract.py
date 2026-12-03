from __future__ import annotations

import argparse
import time
from pathlib import Path

from rpa2src import api
from rpa2src import events as ev
from rpa2src.cli.commands import add_selectors, selector_from
from rpa2src.cli.context import Context
from rpa2src.cli.render import group, human_size
from rpa2src.pipeline.extract import ExtractOptions, extract

NAME = "extract"
HELP = "unpack archives without decompiling"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input", help="game folder or .rpa archive")
    p.add_argument("--try-harder", action="store_true",
                   help="also read archives with unknown headers (heuristic, validated)")
    p.add_argument("-o", "--output", type=Path, help="default: <input>-extracted")
    p.add_argument("--layout", choices=["merged", "per-archive"], default="merged")
    p.add_argument("--if-exists", choices=["fail", "resume", "overwrite"], default="fail")
    p.add_argument("--resume", action="store_const", dest="if_exists", const="resume")
    add_selectors(p)


def run(args: argparse.Namespace, ctx: Context) -> int:
    c = ctx.console
    game = api.open_game(args.input, try_harder=args.try_harder)
    if game.layout.kind == "game":
        out = args.output or game.layout.sibling("-extracted")
        input_root = game.input_path
    else:
        out = args.output or game.root.with_name(f"{game.title}-extracted")
        input_root = game.layout.files[0]
    c.message(f"{c.bold('rpa2src')} extract · {game.title} → {out}")
    t0 = time.monotonic()
    res = extract(
        game.vfs,
        ExtractOptions(out, args.layout, args.if_exists, ctx.jobs, selector_from(args)),
        input_root=input_root,
        sink=c.event_sink("Extract"),
    )
    code = 0 if res.failed == 0 else 3
    c.log_diagnostics(res.diagnostics)
    if c.json_mode:
        sink = c.event_sink("Extract")
        for d in res.diagnostics:
            sink(ev.diag(d))
        sink(ev.summary(
            status=res.status, exit_code=code, written=res.written, failed=res.failed,
            skipped=res.skipped, bytes=res.bytes, output=str(out)))
        return code
    mark = c.green("✓") if res.failed == 0 else c.yellow("!")
    c.message(f"  {mark} Extract     {group(res.written)} files · {human_size(res.bytes)}"
              f"   {time.monotonic() - t0:.1f}s")
    for d in res.diagnostics:
        c.message("  " + d.format())
    if res.skipped:
        c.message(f"  {res.skipped} skipped")
    return code
