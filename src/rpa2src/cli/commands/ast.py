from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rpa2src.cli.context import Context

NAME = "ast"
HELP = "print the raw AST of an .rpyc (for debugging and bug reports)"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("file", type=Path)
    p.add_argument("--comparable", action="store_true",
                   help="drop line numbers and names so dumps can be diffed")
    p.add_argument("--no-pyexpr", action="store_true")
    p.add_argument("--permissive", action="store_true")


def run(args: argparse.Namespace, ctx: Context) -> int:
    from rpa2src.decompile import DecompileOptions, dump_ast, load_rpyc

    script = load_rpyc(args.file.read_bytes(), DecompileOptions(permissive=args.permissive))
    sys.stdout.write(dump_ast(script, comparable=args.comparable, no_pyexpr=args.no_pyexpr))
    return 0
