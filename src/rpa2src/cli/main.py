"""Entry point: argument parsing, default-command routing, error → exit code mapping."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

from rpa2src import __version__
from rpa2src.cli import config
from rpa2src.cli.commands import (
    ast,
    cat,
    convert,
    decompile,
    extract,
    inject,
    inspect,
    ls,
    plugins_cmd,
    verify,
)
from rpa2src.cli.context import Context
from rpa2src.cli.render import Console
from rpa2src.errors import Rpa2SrcError

COMMANDS: list[ModuleType] = [
    inspect, convert, extract, decompile, inject, verify, ls, cat, ast, plugins_cmd,
]
DEFAULT_COMMAND = "convert"

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_PARTIAL, EXIT_INTERRUPTED = 0, 1, 2, 3, 130
EXIT_NO_DUMP = 5
_NO_DUMP_CODES = ("INJ010", "INJ011", "INJ012")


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
    g.add_argument("--config", type=Path, default=argparse.SUPPRESS, metavar="FILE",
                   help="TOML file with option defaults (default: $RPA2SRC_CONFIG)")
    g.add_argument("--log-file", type=Path, default=argparse.SUPPRESS, metavar="FILE",
                   help="write a full debug log to FILE")
    g.add_argument("--plugin", action="append", default=argparse.SUPPRESS, metavar="FILE|MODULE",
                   help="load a plugin file or module (repeatable; runs its code: trust it)")
    g.add_argument("--no-plugins", action="store_true", default=argparse.SUPPRESS,
                   help="do not load installed plugins")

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


_VALUE_OPTS = {"-j", "--jobs", "--color", "--plugin", "--config", "--log-file"}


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


def _run_command(args: argparse.Namespace, ctx: Context) -> int:
    try:
        return int(args._run(args, ctx))
    except Rpa2SrcError as e:
        # drag and drop: the output exists; ask instead of failing (CLI.md)
        if not (e.code == "IN022" and args._dropped and args.if_exists == "fail"
                and sys.stdin.isatty() and not ctx.console.json_mode):
            raise
        ctx.console.error(f"{e.code} {e}")
        while True:
            try:
                answer = input("[R]esume / [O]verwrite / [C]ancel? ").strip().lower()
            except EOFError:
                answer = "c"
            if answer in ("r", "resume", "o", "overwrite", "c", "cancel", ""):
                break
        if answer in ("c", "cancel", ""):
            ctx.console.message("cancelled")
            return EXIT_ERROR
        args.if_exists = "resume" if answer.startswith("r") else "overwrite"
        return int(args._run(args, ctx))


def _load_plugins(args: argparse.Namespace, console: Console) -> None:
    from rpa2src import plugins

    no_installed = getattr(args, "no_plugins", False) or bool(
        os.environ.get("RPA2SRC_NO_PLUGINS"))
    plugins.load(getattr(args, "plugin", []) or [], entry_points=not no_installed)
    for w in plugins.warnings:
        console.message(console.yellow("warning: ") + f"PLG002 {w}")


def owns_console() -> bool:
    """True when the program got its own console window (Windows: started by double click
    or drag and drop), which closes as soon as the program ends."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        processes = (ctypes.c_uint * 2)()
        kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 (Windows only)
        count = kernel32.GetConsoleProcessList(processes, 2)
        return int(count) == 1
    except Exception:
        return False


def main(argv: Sequence[str] | None = None) -> int:
    pause = argv is None and owns_console()
    try:
        return _main(argv)
    finally:
        if pause:
            _pause()


def _pause() -> None:
    with contextlib.suppress(EOFError, KeyboardInterrupt):
        input("\nPress Enter to close")


def _main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    routed, _ = _route_default(args_list)
    dropped = routed != args_list  # `rpa2src <path>`: drag and drop onto the binary
    args_list = routed
    args = parser.parse_args(args_list)
    args._dropped = dropped
    try:
        cfg_path = config.config_path(args_list)
        if cfg_path is not None:
            config.apply(args, parser, config.load(cfg_path), cfg_path,
                         config.given_dests(build_parser, args_list))
    except Rpa2SrcError as e:
        Console(color=getattr(args, "color", "auto")).error(f"{e.code} {e}", e.hint)
        return EXIT_ERROR
    path = getattr(args, "log_file", None)
    try:
        log = Path(path).open("a", encoding="utf-8") if path is not None else None  # noqa: SIM115
    except OSError as e:
        Console(color=getattr(args, "color", "auto")).error(
            f"IN025 cannot open the log file {path}: {e}")
        return EXIT_ERROR
    try:
        return _run(parser, args, args_list, log)
    finally:
        if log is not None:
            log.close()


def _run(parser: argparse.ArgumentParser, args: argparse.Namespace, args_list: list[str],
         log: Any) -> int:
    console = Console(
        quiet=getattr(args, "quiet", False),
        verbose=getattr(args, "verbose", 0) or 0,
        color=getattr(args, "color", "auto"),
        progress=False if getattr(args, "no_progress", False) else None,
        json_mode=getattr(args, "json", False),
        log=log,
    )
    console.log(f"rpa2src {__version__}, Python {sys.version.split()[0]}, {sys.platform}")
    console.log(f"argv: {args_list}")
    if not hasattr(args, "_run"):
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    ctx = Context(console, getattr(args, "jobs", None) or _default_jobs())
    try:
        _load_plugins(args, console)
        code = _run_command(args, ctx)
    except Rpa2SrcError as e:
        console.error(f"{e.code} {e}", getattr(e, "hint", None))
        code = EXIT_NO_DUMP if e.code in _NO_DUMP_CODES else EXIT_ERROR
    except KeyboardInterrupt:
        console.error("interrupted")
        code = EXIT_INTERRUPTED
    except BrokenPipeError:
        # e.g. `rpa2src cat ... | head`
        sys.stderr.close()
        code = EXIT_OK
    except Exception:
        console.log(traceback.format_exc())
        raise
    console.log(f"exit code {code}")
    return code
