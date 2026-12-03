"""Event bus types. Library code reports progress through an EventSink;
the CLI renders events for humans or serializes them as NDJSON (--json)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rpa2src.diagnostics import Diagnostic

EVENT_VERSION = 1


@dataclass(frozen=True)
class Event:
    type: str
    data: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {"v": EVENT_VERSION, "type": self.type, **self.data}


EventSink = Callable[[Event], None]


def null_sink(event: Event) -> None:
    """Default sink: drop everything."""


def stage(name: str, state: str, **data: Any) -> Event:
    return Event("stage", {"stage": name, "state": state, **data})


def progress(name: str, done: int, total: int, **data: Any) -> Event:
    return Event("progress", {"stage": name, "done": done, "total": total, **data})


def item(name: str, path: str, status: str, **data: Any) -> Event:
    return Event("item", {"stage": name, "path": path, "status": status, **data})


def diag(d: Diagnostic) -> Event:
    return Event("diag", d.to_json())


def summary(**data: Any) -> Event:
    return Event("summary", data)
