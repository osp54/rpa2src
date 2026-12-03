"""Classify logical paths into kinds used by --kind selectors and reports."""

from __future__ import annotations

from typing import Literal

Kind = Literal[
    "image", "audio", "video", "font", "script", "translation", "python", "data", "other"
]
KINDS: tuple[str, ...] = (
    "image", "audio", "video", "font", "script", "translation", "python", "data", "other",
)

_EXT: dict[str, Kind] = {}
for _k, _exts in {
    "image": "png jpg jpeg webp avif gif bmp tga ico svg",
    "audio": "ogg opus mp3 wav flac oga m4a aac",
    "video": "webm ogv mkv mp4 avi mpg mpeg mov",
    "font": "ttf otf ttc woff woff2 fnt",
    "script": "rpy rpyc rpym rpymc",
    "python": "py pyc pyo pyd so",
    "data": "json txt csv xml yaml yml toml ini dat bin",
}.items():
    for _e in _exts.split():
        _EXT[_e] = _k  # type: ignore[assignment]


def kind_of(logical: str) -> Kind:
    low = logical.lower()
    if low.startswith("tl/") and low.endswith((".rpy", ".rpyc")):
        return "translation"
    if low.endswith("_ren.py"):
        return "script"
    ext = low.rsplit(".", 1)[-1] if "." in low.rsplit("/", 1)[-1] else ""
    return _EXT.get(ext, "other")


# Signatures used to flag files that look encrypted (name says png, bytes say otherwise).
SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "webp": (b"RIFF",),
    "gif": (b"GIF87a", b"GIF89a"),
    "ogg": (b"OggS",),
    "opus": (b"OggS",),
    "wav": (b"RIFF",),
    "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    "webm": (b"\x1a\x45\xdf\xa3",),
    "mkv": (b"\x1a\x45\xdf\xa3",),
    "ttf": (b"\x00\x01\x00\x00", b"true"),
    "otf": (b"OTTO",),
}


def signature_mismatch(logical: str, head: bytes) -> bool:
    """True if the file's extension has a known signature and ``head`` doesn't match it."""
    ext = logical.lower().rsplit(".", 1)[-1]
    sigs = SIGNATURES.get(ext)
    return sigs is not None and len(head) >= 4 and not head.startswith(sigs)
