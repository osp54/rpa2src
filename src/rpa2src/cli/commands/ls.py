from __future__ import annotations

import argparse
from typing import Any

from rpa2src import api
from rpa2src.cli.commands import add_selectors, selector_from
from rpa2src.cli.context import Context
from rpa2src.cli.render import group
from rpa2src.vfs.entry import Entry

NAME = "ls"
HELP = "list files of the game VFS or of archives"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input")
    p.add_argument("--try-harder", action="store_true",
                   help="also read archives with unknown headers (heuristic, validated)")
    p.add_argument("-l", "--long", action="store_true", help="show size and origin")
    p.add_argument("--tree", action="store_true", help="show folders as a tree")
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
    if args.tree:
        _tree(ctx, [e for e, w in rows if w is None], args.long)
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


def _tree(ctx: Context, entries: list[Entry], long: bool) -> None:
    """Folders first, then files, sorted case-insensitively; sizes summed per folder."""
    root: dict[str, Any] = {}
    for e in entries:
        node = root
        *dirs, name = e.logical.split("/")
        for d in dirs:
            node = node.setdefault(d + "/", {})
        node[name] = e

    def size(node: dict[str, Any]) -> int:
        return sum(size(v) if isinstance(v, dict) else v.size for v in node.values())

    def walk(node: dict[str, Any], prefix: str) -> None:
        items = sorted(node.items(), key=lambda kv: (not isinstance(kv[1], dict),
                                                      kv[0].lower()))
        for i, (name, value) in enumerate(items):
            last = i == len(items) - 1
            branch = "└── " if last else "├── "
            if isinstance(value, dict):
                extra = f"  {ctx.console.dim(group(size(value)))}" if long else ""
                ctx.console.data(f"{prefix}{branch}{ctx.console.bold(name)}{extra}")
                walk(value, prefix + ("    " if last else "│   "))
            else:
                extra = (f"  {ctx.console.dim(f'{group(value.size)}  {value.source_id}')}"
                         if long else "")
                ctx.console.data(f"{prefix}{branch}{name}{extra}")

    walk(root, "")
