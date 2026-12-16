"""RIFF/RF64 WAVE chunks: one walker for reading and one writer for adding chunks (ADR 0027).

The metadata reader (`metadata.py`) and the export path (`export_metadata.py`) both go
through `walk`, so RF64 sizes, odd-size padding and truncated files are handled in one place.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .scan import to_os_path

#: Largest chunk `read_chunks` loads into memory; bigger ones are skipped.
MAX_READ_BYTES = 4 * 1024 * 1024
#: Most chunks a file may have. Real WAVE files carry a handful; a crafted one packed with
#: millions of empty chunks would otherwise cost seconds and about 25x its size in memory on
#: every index and export.
MAX_CHUNKS = 4096
_COPY_BLOCK = 1024 * 1024
_UNKNOWN_SIZE = 0xFFFFFFFF


class RiffError(ValueError):
    """The file is not a WAVE file this module can rewrite."""


@dataclass(frozen=True)
class Chunk:
    id: bytes
    #: Offset of the chunk's payload (after its 8-byte header).
    offset: int
    #: Payload size, real size for RF64 chunks whose header says 0xFFFFFFFF.
    size: int


@dataclass(frozen=True)
class Wave:
    form: bytes  # b"RIFF" or b"RF64"
    chunks: tuple[Chunk, ...]


def _ds64_sizes(data: bytes) -> dict[bytes, int]:
    """An RF64 ds64 payload as chunk id -> real size; b"RF64" holds the form size."""
    if len(data) < 28:
        return {}
    riff_size, data_size, _ = struct.unpack("<QQQ", data[:24])
    sizes = {b"RF64": int(riff_size), b"data": int(data_size)}
    table_len = struct.unpack("<I", data[24:28])[0]
    offset = 28
    for _ in range(min(table_len, 1024)):
        if offset + 12 > len(data):
            break
        cid, csize = struct.unpack("<4sQ", data[offset : offset + 12])
        sizes[cid] = int(csize)
        offset += 12
    return sizes


def walk(f: BinaryIO) -> Wave:
    """The chunks of the WAVE file open in `f`, in file order. A truncated last chunk is cut
    to what is there; raises RiffError when the file is not RIFF/RF64 WAVE or has more than
    `MAX_CHUNKS` chunks."""
    f.seek(0, os.SEEK_END)
    file_size = f.tell()
    f.seek(0)
    header = f.read(12)
    if len(header) < 12:
        raise RiffError("not a WAVE file")
    form, _, wave_id = struct.unpack("<4sI4s", header)
    if form not in (b"RIFF", b"RF64") or wave_id != b"WAVE":
        raise RiffError("not a WAVE file")
    chunks: list[Chunk] = []
    ds64: dict[bytes, int] = {}
    pos = 12
    while pos + 8 <= file_size:
        f.seek(pos)
        cid, size = struct.unpack("<4sI", f.read(8))
        if cid == b"ds64" and form == b"RF64" and 28 <= size <= 1024 * 1024:
            ds64 = _ds64_sizes(f.read(size))
        elif size == _UNKNOWN_SIZE and form == b"RF64":
            if cid not in ds64:
                break
            size = ds64[cid]
        payload = pos + 8
        size = min(size, file_size - payload)
        chunks.append(Chunk(cid, payload, size))
        if len(chunks) > MAX_CHUNKS:
            raise RiffError("too many chunks")
        pos = payload + size + (size & 1)
    return Wave(form, tuple(chunks))


def _matches(cid: bytes, wanted: set[bytes]) -> bool:
    return cid.lower() in wanted


def read_chunks(
    path: str | Path, ids: Iterable[bytes], max_bytes: int = MAX_READ_BYTES
) -> dict[bytes, bytes]:
    """Payloads of the first chunk of each id in `ids` (matched case-insensitively, keyed by
    the id as given). Missing, oversized or unreadable chunks are left out; a file that is not
    WAVE gives {}."""
    by_lower = {i.lower(): i for i in ids}
    out: dict[bytes, bytes] = {}
    try:
        with open(to_os_path(path), "rb") as f:
            wave = walk(f)
            for ch in wave.chunks:
                key = by_lower.get(ch.id.lower())
                if key is None or key in out or not 0 < ch.size <= max_bytes:
                    continue
                f.seek(ch.offset)
                out[key] = f.read(ch.size)
    except (OSError, RiffError):
        return {}
    return out


def _chunk_bytes(cid: bytes, payload: bytes) -> bytes:
    if len(cid) != 4:
        raise ValueError(f"chunk id must be 4 bytes: {cid!r}")
    pad = b"\x00" if len(payload) & 1 else b""
    return struct.pack("<4sI", cid, len(payload)) + payload + pad


def _copy(src: BinaryIO, dst: BinaryIO, start: int, length: int) -> None:
    src.seek(start)
    left = length
    while left > 0:
        block = src.read(min(_COPY_BLOCK, left))
        if not block:
            raise RiffError("file ended early")
        dst.write(block)
        left -= len(block)


def add_chunks(
    path: str | Path,
    chunks: list[tuple[bytes, bytes]],
    keep: Iterable[bytes] = (b"LIST",),
) -> None:
    """Insert `chunks` (id, payload) into the WAVE file at `path`, just before its data chunk.
    Chunks already there with the same ids are replaced, except ids in `keep` (a LIST chunk
    is a container: an added one goes beside the file's own). The file is rewritten through a
    temporary file next to it, so a failure leaves it as it was."""
    if not chunks:
        return
    kept = {k.lower() for k in keep}
    replace = {cid.lower() for cid, _ in chunks} - kept
    new_bytes = b"".join(_chunk_bytes(cid, payload) for cid, payload in chunks)
    os_path = to_os_path(path)
    tmp = f"{os_path}.{os.getpid()}.chunks.tmp"
    try:
        with open(os_path, "rb") as src, open(tmp, "wb") as dst:
            wave = walk(src)
            if not any(ch.id == b"data" for ch in wave.chunks):
                raise RiffError("no data chunk")
            dst.write(b"\x00" * 12)  # header, written once the size is known
            ds64_at: int | None = None
            for ch in wave.chunks:
                if _matches(ch.id, replace):
                    continue
                if ch.id == b"data":
                    dst.write(new_bytes)
                if ch.id == b"ds64":
                    ds64_at = dst.tell() + 8
                header_size = _UNKNOWN_SIZE if ch.size >= _UNKNOWN_SIZE else ch.size
                if wave.form == b"RF64" and ch.id == b"data":
                    header_size = _UNKNOWN_SIZE
                dst.write(struct.pack("<4sI", ch.id, header_size))
                _copy(src, dst, ch.offset, ch.size)
                if ch.size & 1:
                    dst.write(b"\x00")
            form_size = dst.tell() - 8
            dst.seek(0)
            if wave.form == b"RF64":
                dst.write(struct.pack("<4sI4s", b"RF64", _UNKNOWN_SIZE, b"WAVE"))
                if ds64_at is None:
                    raise RiffError("RF64 file without ds64")
                dst.seek(ds64_at)
                dst.write(struct.pack("<Q", form_size))
            else:
                if form_size > 0xFFFFFFFE:
                    raise RiffError("file too large for RIFF")
                dst.write(struct.pack("<4sI4s", b"RIFF", form_size, b"WAVE"))
        os.replace(tmp, os_path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
