"""CLI subcommands. Each module exposes NAME, HELP, add_arguments(parser), run(args, ctx)."""

from __future__ import annotations

import argparse

from rpa2src.kinds import KINDS
from rpa2src.pipeline.select import Selector


def add_selectors(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("selectors (match logical paths, e.g. images/bg.png)")
    g.add_argument("--include", action="append", default=[], metavar="GLOB")
    g.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    g.add_argument("--kind", action="append", default=[], choices=KINDS)
    g.add_argument("--archive", action="append", default=[], metavar="NAME")


def selector_from(args: argparse.Namespace) -> Selector:
    return Selector(
        include=tuple(args.include), exclude=tuple(args.exclude),
        kinds=tuple(args.kind), archives=tuple(args.archive),
    )
