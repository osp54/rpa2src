from __future__ import annotations

import argparse
from collections import Counter
from typing import Any

from rpa2src import api
from rpa2src.cli.context import Context
from rpa2src.cli.render import group, human_size

NAME = "inspect"
HELP = "show what's inside a game: platform, Ren'Py version, archives, scripts"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("input", help="game folder, game/, .exe/.sh, .app, or .rpa")
    p.add_argument("--try-harder", action="store_true",
                   help="also read archives with unknown headers (heuristic, validated)")


def collect(game: api.Game) -> dict[str, Any]:
    vfs = game.vfs
    archives = []
    counts: Counter[str] = Counter()
    for src in vfs.archives:
        n = len(src.index.entries)
        archives.append({
            "path": src.id[4:], "format": src.version,
            "size": src.data_path.stat().st_size, "entries": n,
        })
    for path, err in vfs.broken_archives:
        archives.append({"path": path.name, "format": None, "error": str(err)})
    loose = 0
    translations: set[str] = set()
    for e in vfs.walk():
        low = e.logical.lower()
        if e.source_id.startswith("dir:"):
            loose += 1
        for ext in (".rpyc", ".rpymc", ".rpy", ".rpym"):
            if low.endswith(ext):
                counts[ext[1:]] += 1
        if low.startswith("tl/") and low.count("/") >= 2:
            lang = e.logical.split("/")[1]
            if lang != "None":
                translations.add(lang)
    protections = [d.to_json() for d in vfs.diagnostics if d.code.startswith("ARC0")]
    return {
        "schema": "rpa2src.inspect/1",
        "root": str(game.input_path),
        "title": game.title,
        "platform": game.platform,
        "renpy": game.renpy.to_json(),
        "archives": archives,
        "loose_files": loose,
        "scripts": dict(sorted(counts.items())),
        "translations": sorted(translations),
        "protections": protections,
        "shadowed": len(vfs.shadowed),
        "files": len(vfs),
    }


def run(args: argparse.Namespace, ctx: Context) -> int:
    game = api.open_game(args.input, try_harder=args.try_harder)
    info = collect(game)
    c = ctx.console
    if c.json_mode:
        c.json(info)
        return 0
    rv = game.renpy
    w = c.data
    w(f"{c.bold(game.title):<40} {game.input_path}")
    w(f"  Platform      {game.platform}")
    ver = rv.text if rv.version else "unknown"
    py = f" · python {rv.python}" if rv.python else ""
    w(f"  Ren'Py        {ver}{py}   confidence: {rv.confidence}")
    for e in rv.evidence:
        w(c.dim(f"                  {e.source} → {e.value}"))
    if not rv.supported:
        w(c.red("                  VER010 Ren'Py older than 6.18 is not supported"))
    if info["archives"]:
        for i, a in enumerate(info["archives"]):
            head = "  Archives      " if i == 0 else "                "
            if a.get("error"):
                w(head + c.red(f"{a['path']}  unreadable: {a['error']}"))
            else:
                w(head + f"{a['path']:<28} {a['format']}  {human_size(a['size']):>10}"
                         f"  {group(a['entries']):>7} files")
    else:
        w("  Archives      none")
    w(f"  Loose files   {group(info['loose_files'])}")
    scripts = info["scripts"]
    w("  Scripts       " + (" · ".join(f"{n} .{k}" for k, n in scripts.items()) or "none"))
    w("  Translations  " + (", ".join(info["translations"]) or "none"))
    prot = info["protections"]
    w("  Protection    " + (f"{len(prot)} issue(s) — see above" if prot else "none detected"))
    w(f"  Shadowed      {group(info['shadowed'])} files")
    w(f"  Total         {group(info['files'])} files visible to the game")
    return 0
