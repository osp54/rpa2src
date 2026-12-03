"""Entry point: argument parsing, default-command routing, error → exit code mapping."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from types import ModuleType

from rpa2src import __version__
from rpa2src.cli.commands import cat, extract, inspect, ls
from rpa2src.cli.context import Context
from rpa2src.cli.render import Console
from rpa2src.errors import Rpa2SrcError

COMMANDS: list[ModuleType] = [inspect, extract, ls, cat]
DEFAULT_COMMAND = "convert"

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_PARTIAL, EXIT_INTERRUPTED = 0, 1, 2, 3, 130


def _default_jobs() -> int:
    env = os.environ.get("RPA2SRC_JOBS")
    if env and env.isdigit() and int(env) > 0:
        return int(env)
    return os.cpu_count() or 4


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("global options")
    g.add_argument("-q", "--quiet", action="store_true", default=argparse.SUPPRESS)
    g.add_argument("-v", "--verbose", action="count", default=argparse.SUPPRESS)
    g.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                   help="machine-readable output on stdout")
    g.add_argument("--color", choices=["auto", "always", "never"], default=argparse.SUPPRESS)
    g.add_argument("--no-progress", action="store_true", default=argparse.SUPPRESS)
    g.add_argument("-j", "--jobs", type=int, default=argparse.SUPPRESS, metavar="N")

    parser = argparse.ArgumentParser(
        prog="rpa2src",
        description="Turn a shipped Ren'Py game into a developer project.",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"rpa2src {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    for mod in COMMANDS:
        p = sub.add_parser(mod.NAME, help=mod.HELP, description=mod.HELP, parents=[common])
        mod.add_arguments(p)
        p.set_defaults(_run=mod.run)
    return parser


_VALUE_OPTS = {"-j", "--jobs", "--color"}


def _route_default(argv: list[str]) -> tuple[list[str], str | None]:
    """`rpa2src <path>` means `rpa2src convert <path>` (drag and drop onto the binary).

    Returns the (possibly rewritten) argv and the command it selects.
    """
    names = {mod.NAME for mod in COMMANDS} | {DEFAULT_COMMAND}
    skip = False
    for i, a in enumerate(argv):
        if skip:
            skip = False
            continue
        if a.startswith("-"):
            skip = a in _VALUE_OPTS
            continue
        if a in names:
            return argv, a
        return [*argv[:i], DEFAULT_COMMAND, *argv[i:]], DEFAULT_COMMAND
    return argv, None


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args_list, command = _route_default(args_list)
    if command == DEFAULT_COMMAND and command not in {m.NAME for m in COMMANDS}:
        Console().error("`convert` is not implemented yet (milestone M3)",
                        hint="use `rpa2src extract` to unpack archives for now")
        return EXIT_USAGE
    args = parser.parse_args(args_list)
    console = Console(
        quiet=getattr(args, "quiet", False),
        verbose=getattr(args, "verbose", 0) or 0,
        color=getattr(args, "color", "auto"),
        progress=False if getattr(args, "no_progress", False) else None,
        json_mode=getattr(args, "json", False),
    )
    if not hasattr(args, "_run"):
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    ctx = Context(console, getattr(args, "jobs", None) or _default_jobs())
    try:
        return int(args._run(args, ctx))
    except Rpa2SrcError as e:
        console.error(f"{e.code} {e}", getattr(e, "hint", None))
        return EXIT_ERROR
    except KeyboardInterrupt:
        console.error("interrupted")
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        # e.g. `rpa2src cat ... | head`
        sys.stderr.close()
        return EXIT_OK
