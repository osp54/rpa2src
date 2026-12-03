"""Diagnostic codes are part of the interface: every code used is documented, and every
documented code is used (docs/DIAGNOSTICS.md)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODE = r"[A-Z]{2,4}\d{3}"


def _documented() -> list[tuple[str, str]]:
    text = (ROOT / "docs" / "DIAGNOSTICS.md").read_text("utf-8")
    return re.findall(rf"^\| ({CODE}) \| ([\w/]+) \|", text, re.M)


def _used() -> set[str]:
    used = set()
    for path in (ROOT / "src" / "rpa2src").rglob("*.py"):
        text = path.read_text("utf-8")
        used |= set(re.findall(rf"[\"']({CODE})[\"']", text))
        used |= set(re.findall(rf"f?[\"']({CODE}) ", text))  # "IN025 message" strings
    return used


def test_codes_documented_once_with_a_level() -> None:
    rows = _documented()
    codes = [c for c, _ in rows]
    assert len(codes) == len(set(codes)), "a code is documented twice"
    levels = {part for _, level in rows for part in level.split("/")}
    assert levels <= {"error", "warning", "info"}


def test_used_codes_are_documented() -> None:
    missing = _used() - {c for c, _ in _documented()}
    assert not missing, f"document these in docs/DIAGNOSTICS.md: {sorted(missing)}"


def test_documented_codes_are_used() -> None:
    unused = {c for c, _ in _documented()} - _used()
    assert not unused, f"documented but never emitted: {sorted(unused)}"
