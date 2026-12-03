from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from rpa2src.cli.context import Context

NAME = "ast"
HELP = "print the raw AST of an .rpyc (for debugging and bug reports)"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("file", type=Path)
    p.add_argument("--format", choices=["tree", "json"], default="tree",
                   help="tree: readable dump (default); json: machine-readable")
    p.add_argument("--slot", type=int, choices=[1, 2], default=None,
                   help="read this slot (1: as compiled, 2: after static transforms)")
    p.add_argument("--comparable", action="store_true",
                   help="drop line numbers and names so dumps can be diffed")
    p.add_argument("--no-pyexpr", action="store_true")
    p.add_argument("--permissive", action="store_true")
    p.add_argument("--try-harder", action="store_true",
                   help="also read obfuscated files (heuristic, validated)")


def run(args: argparse.Namespace, ctx: Context) -> int:
    from rpa2src.decompiler import DecompileOptions, ast_json, dump_ast, load_rpyc

    script = load_rpyc(args.file.read_bytes(), DecompileOptions(
        permissive=args.permissive, slot=args.slot, try_harder=args.try_harder))
    if args.format == "json" or ctx.console.json_mode:
        ctx.console.json({"schema": "rpa2src.ast/1", "file": str(args.file),
                          "slot": script.slot, "meta": ast_json_meta(script.meta),
                          "statements": ast_json(script, comparable=args.comparable)})
        return 0
    sys.stdout.write(dump_ast(script, comparable=args.comparable, no_pyexpr=args.no_pyexpr))
    return 0


def ast_json_meta(meta: dict[str, Any]) -> dict[str, Any]:
    return {str(k): v if isinstance(v, (str, int, float, bool)) or v is None else repr(v)
            for k, v in meta.items()}
