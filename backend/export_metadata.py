"""Source metadata carried into an exported file, and loop points (ADR 0027).

An export knows its source (a library WAV) and where in it the output starts. From that:

- **Provenance** (who made the recording, when, where, which take) is always carried.
- **Content** (description, keywords, category) is carried only when the output keeps the
  source's full length: after a trim, split or loop the words may describe sounds that are no
  longer in the file.
- The bext time reference moves by the output's start in the source and is scaled to the output
  rate, so it still points at the same moment.
- A loop export gets an `smpl` chunk with one forward loop over the whole file.

WAV outputs get `bext`, `iXML` and `smpl` chunks; FLAC, MP3, Ogg and Opus get the description
and originator as text tags. Every export path calls `transcode_file`, which calls this.
"""

from __future__ import annotations

import math
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import soundfile as sf

from .metadata import _clean_c_str
from .riff import read_chunks
from .scan import to_os_path

#: iXML elements (local name, any case, anywhere in the tree) that describe what is heard.
#: Dropped from an output that is not the source's full length; everything else is provenance.
IXML_CONTENT_TAGS: frozenset[str] = frozenset(
    {
        "description",
        "bwf_description",
        "keywords",
        "category",
        "subcategory",
        "catid",
        "categoryfull",
        "usercategory",
        "vendorcategory",
        "fxname",
        "tracktitle",
        "title",
        "notes",
        "note",
        "comment",
        "comments",
        "user",
    }
)

_BEXT_FIXED = 602
_DESC = slice(0, 256)
_ORIGINATOR = slice(256, 288)
_TIME_REF = 338
_VERSION = 346
_LOUDNESS = slice(412, 422)


@dataclass(frozen=True)
class SourceLink:
    """Where an export comes from."""

    #: The source file (only a WAV source carries anything); None when the output comes from
    #: audio outside the library, which can still be a loop.
    path: str | None
    #: Seconds into the source where the output's first sample sits; None when the output is
    #: not a plain stretch of the source (its timeline is unknown).
    start_s: float | None
    #: The output is a loop: content fields are dropped and WAV outputs get a loop chunk.
    loop: bool = False


@dataclass(frozen=True)
class Marker:
    """A named point in the output, in frames of the audio being encoded."""

    at: int
    label: str


@dataclass(frozen=True)
class Carried:
    """What one export writes, decided before encoding."""

    bext: bytes | None
    ixml: bytes | None
    #: Text tags for formats without chunks.
    text_tags: dict[str, str]
    loop: bool


def _source_rate_and_frames(path: str) -> tuple[int, int] | None:
    try:
        info = sf.info(to_os_path(path))
    except Exception:
        return None
    return int(info.samplerate), int(info.frames)


def _keeps_full_length(link: SourceLink, source: tuple[int, int], output: tuple[int, int]) -> bool:
    """Starts at the source's first frame and lasts as long, within a frame."""
    if link.loop or link.start_s is None:
        return False
    src_rate, src_frames = source
    out_rate, out_frames = output
    if round(link.start_s * src_rate) != 0:
        return False
    tolerance = max(1.0 / src_rate, 1.0 / out_rate) * 1.5
    return abs(src_frames / src_rate - out_frames / out_rate) <= tolerance


def keeps_full_length(link: SourceLink | None, upload: str | Path) -> bool:
    """The upload is the whole source, unchanged in length (any source format): what decides
    whether source-describing data, content fields and user data, may carry over."""
    if link is None or link.path is None:
        return False
    source = _source_rate_and_frames(link.path)
    output = _source_rate_and_frames(str(upload))
    return source is not None and output is not None and _keeps_full_length(link, source, output)


def _bext(raw: bytes, keep_content: bool, shift: int | None, ratio: float) -> bytes:
    buf = bytearray(raw.ljust(_BEXT_FIXED, b"\x00"))
    if not keep_content:
        buf[_DESC] = b"\x00" * 256
    low, high = struct.unpack_from("<II", buf, _TIME_REF)
    ref = 0 if shift is None else round(((high << 32 | low) + shift) * ratio)
    struct.pack_into("<II", buf, _TIME_REF, ref & 0xFFFFFFFF, (ref >> 32) & 0xFFFFFFFF)
    # Version 2 loudness values describe the source's level, which effects change: fall back
    # to version 1, where these bytes are reserved and zero.
    if struct.unpack_from("<H", buf, _VERSION)[0] >= 2:
        struct.pack_into("<H", buf, _VERSION, 1)
        buf[_LOUDNESS] = b"\x00" * 10
    return bytes(buf)


def _ixml(raw: bytes, keep_content: bool) -> bytes | None:
    if keep_content:
        return raw
    body = raw.split(b"\x00", 1)[0]
    body = body[max(body.find(b"<"), 0) :]
    root = _parse_xml(body)
    if root is None:
        return None  # cannot tell content from provenance: carry nothing
    for parent in list(root.iter()):
        for child in list(parent):
            if isinstance(child.tag, str) and child.tag.split("}")[-1].lower() in (
                IXML_CONTENT_TAGS
            ):
                parent.remove(child)
    if root.tag.startswith("{"):
        # Write a default namespace back as one, not as an "ns0:" prefix.
        uri = root.tag[1:].split("}")[0]
        try:
            return ET.tostring(root, encoding="utf-8", xml_declaration=True, default_namespace=uri)
        except ValueError:
            pass  # unqualified elements under it: keep the prefixes
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


_XML_ENCODING = re.compile(rb"""^<\?xml[^>]*encoding\s*=\s*["']([A-Za-z0-9._-]+)["']""")


def _parse_xml(body: bytes) -> ET.Element | None:
    """Parse iXML bytes: as declared first, then decoded by hand (declared codec, else
    cp1252) for encodings the parser does not take."""
    try:
        return ET.fromstring(body)
    except (ET.ParseError, ValueError, LookupError):
        pass
    declared = _XML_ENCODING.match(body)
    for codec in ([declared.group(1).decode()] if declared else []) + ["cp1252"]:
        try:
            text = body.decode(codec)
            # The declaration names an encoding the text no longer has.
            return ET.fromstring(re.sub(r"^<\?xml[^>]*\?>", "", text))
        except (ET.ParseError, ValueError, LookupError):
            continue
    return None


def plan(link: SourceLink | None, upload: str | Path, out_rate: int | None) -> Carried:
    """What to carry into an export of `upload` (the lossless audio about to be encoded) at
    `out_rate` (None: the upload's rate)."""
    if link is None:
        return Carried(None, None, {}, False)
    if link.path is None:
        return Carried(None, None, {}, link.loop)
    try:
        up = sf.info(to_os_path(upload))
    except Exception:
        return Carried(None, None, {}, link.loop)
    up_rate, up_frames = int(up.samplerate), int(up.frames)
    rate = out_rate or up_rate
    source = _source_rate_and_frames(link.path) if link.path.lower().endswith(".wav") else None
    chunks = read_chunks(link.path, (b"bext", b"iXML")) if source else {}
    if not source or not chunks:
        return Carried(None, None, {}, link.loop)
    src_rate = source[0]
    keep_content = _keeps_full_length(link, source, (up_rate, up_frames))
    shift = (
        round(link.start_s * src_rate)
        if link.start_s is not None and math.isfinite(link.start_s) and link.start_s >= 0
        else None
    )

    bext_raw = chunks.get(b"bext")
    bext = _bext(bext_raw, keep_content, shift, rate / src_rate) if bext_raw else None
    ixml = _ixml(chunks[b"iXML"], keep_content) if b"iXML" in chunks else None

    tags: dict[str, str] = {}
    if bext_raw:
        padded = bext_raw.ljust(_BEXT_FIXED, b"\x00")
        if keep_content and (desc := _clean_c_str(padded[_DESC])):
            tags["description"] = desc
        if originator := _clean_c_str(padded[_ORIGINATOR]):
            tags["originator"] = originator
    return Carried(_even(bext), _even(ixml), tags, link.loop)


def _even(payload: bytes | None) -> bytes | None:
    """Payloads padded to an even size with a NUL: some readers mishandle odd-sized chunks
    before `data` in RF64 files, and both chunks are NUL-terminated text at the end."""
    if payload is None or len(payload) % 2 == 0:
        return payload
    return payload + b"\x00"


def marker_chunks(markers: list[Marker], scale: float, frames: int) -> list[tuple[bytes, bytes]]:
    """A `cue ` chunk with one point per marker and a `LIST`/`adtl` chunk naming each one;
    positions are scaled by `scale` (output rate / input rate) and kept inside `frames`."""
    if not markers:
        return []
    points = b""
    labels = b""
    for i, m in enumerate(sorted(markers, key=lambda m: m.at), start=1):
        at = min(max(0, round(m.at * scale)), max(0, frames - 1))
        # id, play-order position, chunk "data", chunk start, block start, sample offset
        points += struct.pack("<II4sIII", i, at, b"data", 0, 0, at)
        text = m.label.encode("utf-8") + b"\x00"
        labels += struct.pack("<4sII", b"labl", 4 + len(text), i) + text
        if len(text) % 2:
            labels += b"\x00"
    cue = struct.pack("<I", len(markers)) + points
    return [(b"cue ", cue), (b"LIST", b"adtl" + labels)]


def smpl_chunk(path: str | Path) -> bytes:
    """An `smpl` payload with one forward loop over every frame of the WAV at `path`."""
    info = sf.info(to_os_path(path))
    period_ns = round(1_000_000_000 / info.samplerate)
    last = max(0, int(info.frames) - 1)
    # manufacturer, product, sample period, MIDI unity note 60, pitch fraction, SMPTE format
    # and offset, one loop, no sampler data; then cue id 0, forward, start, end (inclusive),
    # fraction, infinite play count.
    header = struct.pack("<9I", 0, 0, period_ns, 60, 0, 0, 0, 1, 0)
    return header + struct.pack("<6I", 0, 0, 0, last, 0, 0)
