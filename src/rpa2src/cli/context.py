from __future__ import annotations

from dataclasses import dataclass

from rpa2src.cli.render import Console


@dataclass
class Context:
    console: Console
    jobs: int
