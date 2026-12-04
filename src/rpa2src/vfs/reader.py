"""Open VFS entries as streams. Archive members are read segment by segment through a private
file handle (portable; os.pread does not exist on Windows)."""

from __future__ import annotations

import io
from typing import BinaryIO

from rpa2src.vfs.entry import ArchiveMember, Entry, LooseFile


class _MemberReader(io.RawIOBase):
    def __init__(self, member: ArchiveMember) -> None:
        self._f = member.archive.open("rb", buffering=0)
        self._segments = member.segments
        self._seg = 0
        self._pos = 0  # position inside current segment (prefix + data, `size` in all)

    def readable(self) -> bool:
        return True

    def readinto(self, buf: bytearray | memoryview) -> int:  # type: ignore[override]
        view = memoryview(buf).cast("B")
        while self._seg < len(self._segments):
            seg = self._segments[self._seg]
            prefix = seg.prefix[: seg.size]
            if self._pos < len(prefix):
                chunk = prefix[self._pos : self._pos + len(view)]
            else:
                off = self._pos - len(prefix)
                want = min(len(view), seg.data_length - off)
                chunk = b""
                if want > 0:
                    self._f.seek(seg.offset + off)
                    chunk = self._f.read(want)
                if want > 0 and not chunk:
                    raise OSError("archive is truncated")
            if not chunk:
                self._seg += 1
                self._pos = 0
                continue
            n = len(chunk)
            view[:n] = chunk
            self._pos += n
            return n
        return 0

    def close(self) -> None:
        if not self.closed:
            self._f.close()
        super().close()


def open_entry(entry: Entry, buffer_size: int = 1 << 20) -> BinaryIO:
    if isinstance(entry.origin, LooseFile):
        return entry.origin.path.open("rb")
    return io.BufferedReader(_MemberReader(entry.origin), buffer_size)
