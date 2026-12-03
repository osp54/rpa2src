"""Human/JSON output. stdout carries data, stderr carries messages and progress."""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any, TextIO

from rpa2src import events as ev


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    raise AssertionError


def group(n: int) -> str:
    return f"{n:,}".replace(",", " ")


class Console:
    def __init__(
        self,
        *,
        quiet: bool = False,
        verbose: int = 0,
        color: str = "auto",
        progress: bool | None = None,
        json_mode: bool = False,
        err: TextIO | None = None,
        out: TextIO | None = None,
    ) -> None:
        self.err = err or sys.stderr
        self.out = out or sys.stdout
        self.quiet = quiet
        self.verbose = verbose
        self.json_mode = json_mode
        tty = self.err.isatty()
        if color == "auto":
            self.color = tty and "NO_COLOR" not in os.environ
        else:
            self.color = color == "always"
        self.progress_enabled = (tty and not quiet) if progress is None else progress
        self._progress_line = False
        self._last_draw = 0.0

    # -- styling -------------------------------------------------------------------
    def style(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.color else text

    def bold(self, t: str) -> str:
        return self.style(t, "1")

    def dim(self, t: str) -> str:
        return self.style(t, "2")

    def green(self, t: str) -> str:
        return self.style(t, "32")

    def yellow(self, t: str) -> str:
        return self.style(t, "33")

    def red(self, t: str) -> str:
        return self.style(t, "31")

    # -- messages (stderr) -----------------------------------------------------------
    def _clear_progress(self) -> None:
        if self._progress_line:
            self.err.write("\r\x1b[2K")
            self._progress_line = False

    def message(self, text: str = "") -> None:
        if self.quiet:
            return
        self._clear_progress()
        print(text, file=self.err)

    def error(self, text: str, hint: str | None = None) -> None:
        self._clear_progress()
        print(self.red("error: ") + text, file=self.err)
        if hint:
            print(self.dim("hint: ") + hint, file=self.err)

    def progress(self, label: str, done: int, total: int, extra: str = "") -> None:
        if not self.progress_enabled:
            return
        now = time.monotonic()
        if done < total and now - self._last_draw < 0.1:
            return
        self._last_draw = now
        width = 24
        filled = int(width * done / total) if total else width
        bar = "█" * filled + "░" * (width - filled)
        self.err.write(f"\r\x1b[2K  {label:<12} {bar} {group(done)}/{group(total)} {extra}")
        self.err.flush()
        self._progress_line = True

    # -- data (stdout) ---------------------------------------------------------------
    def data(self, text: str) -> None:
        print(text, file=self.out)

    def json(self, obj: Any) -> None:
        print(json.dumps(obj, ensure_ascii=False, indent=2), file=self.out)

    def event_sink(self, label: str) -> ev.EventSink:
        """Sink that renders events: NDJSON on stdout in --json mode, progress otherwise."""
        if self.json_mode:
            def emit(e: ev.Event) -> None:
                print(json.dumps(e.to_json(), ensure_ascii=False), file=self.out, flush=True)
            return emit

        def render(e: ev.Event) -> None:
            if e.type == "progress":
                d = e.data
                extra = ""
                if "bytes_total" in d:
                    extra = f"{human_size(d.get('bytes', 0))}/{human_size(d['bytes_total'])}"
                self.progress(label, d["done"], d["total"], extra)
            elif e.type == "diag" and self.verbose:
                self.message(f"  {e.data.get('code')} {e.data.get('path', '')} "
                             f"{e.data.get('message')}")
        return render
