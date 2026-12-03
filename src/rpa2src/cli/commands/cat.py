from __future__ import annotations

import argparse
import shutil
import sys

from rpa2src import api
from rpa2src.cli.context import Context
from rpa2src.errors import InputError

NAME = "cat"
HELP = "write one file from the game VFS to stdout"

_COMPILED = (".rpyc", ".rpymc")


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input")
    p.add_argument("path", help="logical path, e.g. gui/textbox.png")
    p.add_argument("--decompile", action="store_true",
                   help="for a compiled script (.rpyc/.rpymc): print the decompiled source")
    p.add_argument("--try-harder", action="store_true",
                   help="also read archives with unknown headers (heuristic, validated)")


def run(args: argparse.Namespace, ctx: Context) -> int:
    game = api.open_game(args.input, try_harder=args.try_harder)
    entry = game.vfs.get(args.path)
    if entry is None:
        raise InputError(f"{args.path}: not found in the game", code="VFS001",
                         hint="list files with `rpa2src ls`")
    if args.decompile:
        return _decompile(args, ctx, game)
    with game.vfs.open(args.path) as src:
        shutil.copyfileobj(src, sys.stdout.buffer, 1 << 20)
    sys.stdout.buffer.flush()
    return 0


def _decompile(args: argparse.Namespace, ctx: Context, game: api.Game) -> int:
    from rpa2src.decompiler import DecompileOptions, decompile_rpyc
    from rpa2src.diagnostics import Level

    if not args.path.lower().endswith(_COMPILED):
        raise InputError(f"{args.path}: --decompile needs a compiled script (.rpyc, .rpymc)",
                         code="IN033")
    with game.vfs.open(args.path) as src:
        data = src.read()
    result = decompile_rpyc(data, DecompileOptions(
        try_harder=args.try_harder, renpy_version=game.renpy.version))
    for d in result.diagnostics:
        if d.level in (Level.WARNING, Level.ERROR) or ctx.console.verbose:
            ctx.console.message(f"  {d.format()}")
    sys.stdout.write(result.text)
    return 0
