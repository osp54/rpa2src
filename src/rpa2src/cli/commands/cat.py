from __future__ import annotations

import argparse
import shutil
import sys

from rpa2src import api
from rpa2src.cli.context import Context
from rpa2src.errors import InputError

NAME = "cat"
HELP = "write one file from the game VFS to stdout"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input")
    p.add_argument("--try-harder", action="store_true",
                   help="also read archives with unknown headers (heuristic, validated)")
    p.add_argument("path", help="logical path, e.g. gui/textbox.png")


def run(args: argparse.Namespace, ctx: Context) -> int:
    game = api.open_game(args.input, try_harder=args.try_harder)
    entry = game.vfs.get(args.path)
    if entry is None:
        raise InputError(f"{args.path}: not found in the game", code="VFS001",
                         hint="list files with `rpa2src ls`")
    with game.vfs.open(args.path) as src:
        shutil.copyfileobj(src, sys.stdout.buffer, 1 << 20)
    sys.stdout.buffer.flush()
    return 0
