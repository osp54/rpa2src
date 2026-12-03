from __future__ import annotations

import argparse

from rpa2src import api
from rpa2src.cli.commands import add_selectors, selector_from
from rpa2src.cli.context import Context
from rpa2src.cli.render import group

NAME = "ls"
HELP = "list files of the game VFS or of archives"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input")
    p.add_argument("--try-harder", action="store_true",
                   help="also read archives with unknown headers (heuristic, validated)")
    p.add_argument("-l", "--long", action="store_true", help="show size and origin")
    p.add_argument("--shadowed", action="store_true", help="also list shadowed copies")
    p.add_argument("--sort", choices=["name", "size", "origin"], default="name")
    add_selectors(p)


def run(args: argparse.Namespace, ctx: Context) -> int:
    game = api.open_game(args.input, try_harder=args.try_harder)
    sel = selector_from(args)
    rows = [
        (e, w) for e, w in (game.vfs.all_entries() if args.shadowed
                            else ((e, None) for e in game.vfs.walk()))
        if sel.matches(e)
    ]
    key = {
        "name": lambda r: (r[0].logical.lower(), r[1] is not None),
        "size": lambda r: (-r[0].size, r[0].logical),
        "origin": lambda r: (r[0].source_id, r[0].logical),
    }[args.sort]
    rows.sort(key=key)
    c = ctx.console
    if c.json_mode:
        c.json({
            "schema": "rpa2src.ls/1",
            "files": [
                {"path": e.logical, "size": e.size, "origin": e.source_id,
                 **({"shadowed_by": w.source_id} if w else {})}
                for e, w in rows
            ],
        })
        return 0
    if args.long:
        c.data(f"{'SIZE':>12}  {'ORIGIN':<28} PATH")
    for e, w in rows:
        if args.long:
            tail = c.dim(f"   shadowed by {w.source_id}") if w else ""
            c.data(f"{group(e.size):>12}  {e.source_id:<28} {e.logical}{tail}")
        else:
            c.data(e.logical)
    return 0
