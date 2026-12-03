"""Decompiler options shared by `convert` and `decompile`."""

from __future__ import annotations

import argparse
from typing import Any

from rpa2src.errors import InputError


def add_decompile_options(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("decompiler")
    g.add_argument("--try-harder", action="store_true",
                   help="anti-obfuscation heuristics for scripts and archives (slower)")
    g.add_argument("--init-offset", choices=["auto", "on", "off"], default="auto",
                   help="auto: use `init offset` unless the game's Ren'Py predates it (6.99.10)")
    g.add_argument("--sl-displayable", action="append", default=[], metavar="NAME=SPEC",
                   help="user-defined screen displayable: NAME=DISPLAYABLE[-0|-1|-many]")
    g.add_argument("--line-layout", choices=["preserve", "compact"], default="preserve")
    g.add_argument("--permissive", action="store_true",
                   help="turn unknown pickled classes into inert stubs instead of failing")


def parse_sl_spec(spec: str) -> tuple[str, tuple[str, str]]:
    name, eq, rest = spec.partition("=")
    if not eq or not name or not rest:
        raise InputError(f"bad --sl-displayable {spec!r}", code="IN030",
                         hint="format: NAME=DISPLAYABLE[-0|-1|-many]")
    disp, dash, children = rest.rpartition("-")
    if not dash or children not in ("0", "1", "many"):
        disp, children = rest, "many"
    return name, (disp, children)


def decompile_options(args: argparse.Namespace) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "init_offset": args.init_offset,
        "line_layout": args.line_layout,
        "try_harder": args.try_harder,
        "permissive": args.permissive,
        "sl_custom_names": dict(parse_sl_spec(s) for s in args.sl_displayable),
    }
    if getattr(args, "translate", None):
        opts["translate"] = args.translate
    return opts
