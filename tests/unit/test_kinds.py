"""File kinds and the "looks encrypted" check (ARC041)."""

from __future__ import annotations

import pytest

from rpa2src.kinds import content_kinds, kind_of, signature_mismatch

PAD = b"\x00" * 16


def test_kind_of() -> None:
    assert kind_of("images/bg.PNG") == "image"
    assert kind_of("tl/french/script.rpyc") == "translation"
    assert kind_of("lib/x_ren.py") == "script"
    assert kind_of("README") == "other"


@pytest.mark.parametrize(("name", "head"), [
    ("a.png", b"\x89PNG\r\n\x1a\n" + PAD),
    # the engine decodes by content: Summertime Saga ships WebP and SVG named .png
    ("a.png", b"RIFF\x10\x00\x00\x00WEBPVP8 "),
    ("a.png", b'<svg width="10" height="10"'),
    ("a.jpg", b"RIFF\x10\x00\x00\x00WEBPVP8L"),
    ("a.webp", b"\x89PNG\r\n\x1a\n" + PAD),
    ("a.png", b"\x00\x00\x00\x1cftypavif" + PAD),
    ("a.ogg", b"OggS" + PAD),
    ("a.mp3", b"OggS" + PAD),
    ("a.wav", b"RIFF\x10\x00\x00\x00WAVEfmt "),
    ("a.webm", b"\x1a\x45\xdf\xa3" + PAD),
    ("a.mkv", b"\x00\x00\x00\x20ftypisom" + PAD),
    ("a.ttf", b"OTTO" + PAD),
    ("a.otf", b"\x00\x01\x00\x00" + PAD),
    ("a.txt", b"\x12\x34\x56\x78" + PAD),  # no signature to check
    ("a.png", b"\x89P"),  # too short to tell
])
def test_plausible(name: str, head: bytes) -> None:
    assert not signature_mismatch(name, head)


@pytest.mark.parametrize(("name", "head"), [
    ("a.png", b"\x12\x34\x56\x78" + PAD),
    ("a.png", b"RIFF\x10\x00\x00\x00WAVEfmt "),  # audio named .png
    ("a.ogg", b"\x89PNG\r\n\x1a\n" + PAD),
    ("a.ttf", b"\x89PNG\r\n\x1a\n" + PAD),
    ("a.webm", b"ENC1" + PAD),
])
def test_mismatch(name: str, head: bytes) -> None:
    assert signature_mismatch(name, head)


def test_content_kinds() -> None:
    assert content_kinds(b"OggS" + PAD) == {"audio", "video"}
    assert content_kinds(b"garbage" + PAD) == frozenset()
