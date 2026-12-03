"""`rpa2src plugins`: list the plugins that are loaded and what they provide."""

from __future__ import annotations

import argparse

from rpa2src import plugins
from rpa2src.cli.context import Context

NAME = "plugins"
HELP = "list loaded plugins (installed ones and --plugin files)"


def add_arguments(p: argparse.ArgumentParser) -> None:
    pass


def run(args: argparse.Namespace, ctx: Context) -> int:
    c = ctx.console
    loaded = plugins.loaded()
    if c.json_mode:
        c.json({"schema": "rpa2src.plugins/1",
                "plugins": [p.to_json() for p in loaded],
                "warnings": list(plugins.warnings)})
        return 0
    if not loaded:
        c.message("no plugins loaded")
        return 0
    for p in loaded:
        version = f" {p.version}" if p.version else ""
        c.data(f"{p.name}{version}  {c.dim(p.origin)}")
        c.data(f"  provides: {', '.join(p.provides) or 'nothing'}")
    return 0
