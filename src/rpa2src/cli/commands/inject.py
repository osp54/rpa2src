from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from rpa2src import api
from rpa2src import events as ev
from rpa2src.cli.context import Context
from rpa2src.cli.render import Console, group
from rpa2src.errors import InputError
from rpa2src.injection import INJECTOR, InjectOptions, inject, remove_injector

NAME = "inject"
HELP = "run the game once so it hands over its own scripts and files (protected games)"



def add_inject_options(p: argparse._ActionsContainer, prefix: str = "") -> None:
    """Options shared by `inject` and `convert --inject` (prefixed there)."""
    p.add_argument(f"--{prefix}what", choices=["auto", "scripts", "all"], default="auto",
                   help="auto: scripts + files unreadable offline or looking encrypted")
    p.add_argument(f"--{prefix}include", action="append", default=[], metavar="NAME",
                   help="also capture this file (repeatable)")
    p.add_argument(f"--{prefix}timeout", type=float, default=300, metavar="SECONDS")
    p.add_argument(f"--{prefix}show-window", action="store_true",
                   help="let the game open its window (default: headless)")


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input", help="the game folder")
    p.add_argument("-o", "--output", type=Path, help="default: <input>-dump next to the game")
    p.add_argument("--if-exists", choices=["fail", "overwrite"], default="fail")
    add_inject_options(p)
    p.add_argument("--no-launch", action="store_true",
                   help="only install the injector; start the game yourself")
    p.add_argument("--yes", action="store_true", help="do not ask before running the game")
    p.add_argument("--remove", action="store_true",
                   help="remove a leftover injector from the game folder and exit")


def confirm(c: Console, game: api.Game, dump: Path, yes: bool) -> None:
    if yes:
        return
    if c.json_mode or not sys.stdin.isatty():
        raise InputError("injection runs the game and needs confirmation", code="IN040",
                         hint="pass --yes to confirm")
    assert game.layout.game_dir is not None
    c.message(c.yellow("This will RUN THE GAME") + " so it can decrypt its own files.")
    c.message(f"  injector  {game.layout.game_dir / INJECTOR}  (plain text, removed afterwards)")
    c.message(f"  dump      {dump}")
    sys.stderr.write("Continue? [y/N] ")
    sys.stderr.flush()
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise InputError("cancelled", code="IN040")


def progress_sink(c: Console) -> ev.EventSink:
    """Render the payload's events as progress lines (NDJSON in --json mode)."""
    if c.json_mode:
        return c.event_sink("Inject")
    totals: dict[str, int] = {}

    def render(e: ev.Event) -> None:
        d: dict[str, Any] = e.data
        if e.type == "inject.stage":
            totals[d["stage"]] = int(d.get("total", 0))
        elif e.type == "inject.item":
            stage = d["stage"]
            c.progress(stage.capitalize(), int(d.get("done", 0)), totals.get(stage, 0))
        elif e.type == "stage" and d.get("stage") == "wait":
            c.message(f"Waiting for the game to start. Injector: {d.get('injector')}")
    return render


def run(args: argparse.Namespace, ctx: Context) -> int:
    c = ctx.console
    game = api.open_game(args.input, try_harder=True)
    if game.layout.game_dir is None:
        raise InputError("inject needs a game folder", code="IN003")
    if args.remove:
        removed = remove_injector(game.layout.game_dir)
        for p in removed:
            c.message(f"removed {p}")
        if not removed:
            c.message("no injector found")
        return 0
    dump = args.output or game.layout.sibling("-dump")
    rv = game.renpy
    c.message(f"{c.bold('rpa2src')} · {game.title} · Ren'Py {rv.text} · {game.platform}")
    confirm(c, game, dump, args.yes)
    opts = InjectOptions(dump, what=args.what, include=args.include, timeout=args.timeout,
                         launch=not args.no_launch, if_exists=args.if_exists,
                         show_window=args.show_window)
    res = inject(game, opts, progress_sink(c))
    c.log_diagnostics(res.diagnostics)
    if c.json_mode:
        sink = c.event_sink("Inject")
        for d in res.diagnostics:
            sink(ev.diag(d))
        sink(ev.summary(status="ok", exit_code=0, scripts=res.scripts, files=res.files,
                        errors=len(res.errors), output=str(dump)))
        return 0
    ok = c.green("✓")
    c.message(f"  {ok} Game        Ren'Py {res.renpy} (Python {res.python})  {res.seconds:.1f}s")
    c.message(f"  {ok} Scripts     {group(res.scripts)}")
    c.message(f"  {ok} Files       {group(res.files)}")
    c.message(f"  {ok} Cleanup     game closed · injector removed")
    for d in res.diagnostics:
        c.message("  " + d.format())
    c.message()
    c.message(f"Dump ready: {dump}")
    c.message(f"Next: rpa2src convert {game.input_path}    (the dump is picked up automatically)")
    return 0
