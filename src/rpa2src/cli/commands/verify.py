from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rpa2src import events as ev
from rpa2src.cli.context import Context
from rpa2src.cli.render import human_size
from rpa2src.diagnostics import Level
from rpa2src.errors import InputError, Rpa2SrcError
from rpa2src.verify import (
    Sdk,
    download,
    find_cached,
    open_sdk,
    parse_version,
    read_manifest,
    verify_project,
)

NAME = "verify"
HELP = "recompile a converted project with the Ren'Py SDK and compare it with the original"

EXIT_DIFFERS = 4

WARNING = ("Compiling with the Ren'Py SDK runs the game's init code (python blocks, "
           "init python, imported modules). Only verify games you trust, or run this in a "
           "sandbox or container.")


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("project", type=Path, help="a project made by `rpa2src convert`")
    p.add_argument("--against", type=Path, metavar="INPUT",
                   help="the original game (default: the input recorded in the manifest, "
                        "else the compiled scripts kept in old-game/)")
    sdk = p.add_mutually_exclusive_group()
    sdk.add_argument("--sdk", type=Path, metavar="PATH", help="an unpacked Ren'Py SDK")
    sdk.add_argument("--sdk-version", metavar="X.Y.Z",
                     help="SDK from the cache (default: the game's Ren'Py version)")
    p.add_argument("--download", action="store_true",
                   help="download the SDK from renpy.org if it is not cached")
    p.add_argument("--keep-temp", action="store_true", help="keep the recompiled work copy")
    p.add_argument("--timeout", type=float, default=1800, metavar="SECONDS",
                   help="limit for the SDK compile (default: 1800)")
    p.add_argument("--yes", action="store_true",
                   help="confirm running the game's init code without asking")


def _resolve_sdk(args: argparse.Namespace, ctx: Context) -> Sdk:
    if args.sdk is not None:
        return open_sdk(args.sdk)
    text = args.sdk_version or read_manifest(args.project).get("input", {}).get(
        "renpy", {}).get("version")
    if not text:
        raise InputError("the game's Ren'Py version is unknown", code="VER026",
                         hint="pass --sdk PATH or --sdk-version X.Y.Z")
    version = parse_version(text)
    cached = find_cached(version)
    if cached is not None:
        return cached
    if not args.download:
        raise InputError(f"Ren'Py SDK {text} is not in the cache", code="VER026",
                         hint="add --download, or pass --sdk PATH to an unpacked SDK")
    c = ctx.console
    c.message(f"Downloading Ren'Py SDK {text} from renpy.org …")

    def progress(done: int, total: int) -> None:
        if total:
            c.progress("Download", done, total, f"{human_size(done)}/{human_size(total)}")

    return download(version, progress)


def _confirm(args: argparse.Namespace, ctx: Context) -> None:
    c = ctx.console
    if args.yes:
        return
    if c.json_mode or not sys.stdin.isatty():
        raise InputError("verify runs the game's init code and needs confirmation",
                         code="IN040", hint="pass --yes to confirm")
    c.message(c.yellow("⚠ ") + WARNING)
    sys.stderr.write("Continue? [y/N] ")
    sys.stderr.flush()
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise InputError("cancelled", code="IN040")


def run(args: argparse.Namespace, ctx: Context) -> int:
    c = ctx.console
    read_manifest(args.project)  # fail early on a non-project
    sdk = _resolve_sdk(args, ctx)
    _confirm(args, ctx)

    def sink(e: ev.Event) -> None:
        if not c.json_mode and e.type == "stage" and e.data.get("stage") == "compile":
            c.message(f"Compiling with Ren'Py SDK {sdk.text} ({sdk.root}) …")

    res = verify_project(args.project, sdk, against=args.against, keep_temp=args.keep_temp,
                         timeout=args.timeout, sink=sink)
    code = 0 if res.ok else EXIT_DIFFERS
    c.log_diagnostics(res.diagnostics)
    if c.json_mode:
        c.json(res.to_json())
        return code

    for d in res.diagnostics:
        if d.level is not Level.INFO or c.verbose:
            c.message("  " + d.format())
    rows = [("identical", c.green), ("equivalent", c.green), ("differs", c.red),
            ("failed", c.red), ("skipped", c.yellow)]
    for status, color in rows:
        n = res.count(status)
        if not n and status not in ("identical", "differs"):
            continue
        note = "   (line numbers or layout differ)" if status == "equivalent" else ""
        c.message(f"  {color(f'{status:<11}')} {n:>5}{note}")
    for f in res.files:
        if f.status == "differs":
            c.message(f"    {f.path}: {f.where}")
            c.message(c.dim(f"        original:   {f.original}"))
            c.message(c.dim(f"        recompiled: {f.recompiled}"))
        elif f.status in ("failed", "skipped") and (f.status == "failed" or c.verbose):
            c.message(f"    {f.path}: {f.reason}")
    matched = res.count("identical") + res.count("equivalent")
    checked = matched + res.count("differs") + res.count("failed")
    c.message(f"Verdict: {matched}/{checked} match." + (f" Against: {res.against}"
                                                        if c.verbose else ""))
    if res.workdir is not None:
        c.message(f"Work copy kept in {res.workdir}")
    if checked == 0:
        raise Rpa2SrcError("nothing to verify", code="VER027",
                           hint="the project has no decompiled scripts")
    return code
