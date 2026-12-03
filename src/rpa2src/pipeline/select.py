"""Selectors over logical paths: --include/--exclude globs, --kind, --archive."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property

from rpa2src.kinds import kind_of
from rpa2src.vfs.entry import Entry


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """'**' matches across directories, '*' and '?' within one path component."""
    i, out = 0, []
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE)


@dataclass(frozen=True)
class Selector:
    include: Sequence[str] = ()
    exclude: Sequence[str] = ()
    kinds: Sequence[str] = ()
    archives: Sequence[str] = field(default_factory=tuple)

    @cached_property
    def _inc(self) -> list[re.Pattern[str]]:
        return [glob_to_regex(p) for p in self.include]

    @cached_property
    def _exc(self) -> list[re.Pattern[str]]:
        return [glob_to_regex(p) for p in self.exclude]

    def _archive_ok(self, e: Entry) -> bool:
        if not self.archives:
            return True
        if not e.source_id.startswith("rpa:"):
            return False
        name = e.source_id.rsplit("/", 1)[-1].lower()
        stem = name.rsplit(".", 1)[0]
        return any(a.lower() in (name, stem) for a in self.archives)

    def matches(self, e: Entry) -> bool:
        if self._inc and not any(p.match(e.logical) for p in self._inc):
            return False
        if any(p.match(e.logical) for p in self._exc):
            return False
        if self.kinds and kind_of(e.logical) not in self.kinds:
            return False
        return self._archive_ok(e)
