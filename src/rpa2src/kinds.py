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


#: what each kind of file may contain: Ren'Py decodes images, audio, video and fonts by
#: their content, so a WebP named .png is fine. (offset, magic, kinds)
_CONTENT: tuple[tuple[int, bytes, frozenset[str]], ...] = tuple(
    (off, magic, frozenset(kinds.split())) for off, magic, kinds in (
        (0, b"\x89PNG\r\n\x1a\n", "image"),
        (0, b"\xff\xd8\xff", "image"),
        (0, b"GIF87a", "image"),
        (0, b"GIF89a", "image"),
        (0, b"BM", "image"),
        (0, b"\x00\x00\x01\x00", "image"),  # ico
        (0, b"<svg", "image"),
        (0, b"<?xml", "image"),
        (0, b"\xff\x0a", "image"),  # jpeg xl
        (0, b"\x00\x00\x00\x0cJXL ", "image"),
        (8, b"WEBP", "image"),
        (8, b"WAVE", "audio"),
        (8, b"AVI ", "video"),
        (4, b"ftypavi", "image"),  # avif, avis
        (4, b"ftypM4A", "audio"),
        (4, b"ftyp", "audio video"),  # mp4, mov, m4a
        (0, b"OggS", "audio video"),  # vorbis/opus, theora
        (0, b"fLaC", "audio"),
        (0, b"ID3", "audio"),
        (0, b"\xff\xfb", "audio"),
        (0, b"\xff\xf3", "audio"),
        (0, b"\xff\xf2", "audio"),
        (0, b"\xff\xf1", "audio"),  # aac adts
        (0, b"\xff\xf9", "audio"),
        (0, b"\x1a\x45\xdf\xa3", "audio video"),  # webm, mkv
        (0, b"\x00\x00\x01\xba", "video"),  # mpeg
        (0, b"\x00\x01\x00\x00", "font"),
        (0, b"true", "font"),
        (0, b"OTTO", "font"),
        (0, b"ttcf", "font"),
        (0, b"wOFF", "font"),
        (0, b"wOF2", "font"),
    ))


def content_kinds(head: bytes) -> frozenset[str]:
    """The kinds of media the first bytes of a file can belong to (empty: unknown)."""
    for off, magic, kinds in _CONTENT:
        if head[off:off + len(magic)] == magic:
            return kinds
    return frozenset()


def signature_mismatch(logical: str, head: bytes) -> bool:
    """True if the bytes are not a known format of the kind the extension says.

    Only extensions with a known signature are checked; for those, any format of the same
    kind is accepted, since the engine looks at the content (a WebP named .png loads).
    """
    ext = logical.lower().rsplit(".", 1)[-1]
    if ext not in SIGNATURES or len(head) < 4:
        return False
    return _EXT[ext] not in content_kinds(head)
