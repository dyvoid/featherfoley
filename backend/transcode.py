"""Encode Studio output to the format chosen in the Save / Download dialog.

The browser always sends a lossless WAV; ffmpeg (bundled, ADR 0012) writes the requested
format, so the web app needs no encoders. Every reduction to 16-bit is dithered here, and only
here (ADR 0026), so the Studio, the CLI and MCP all get the same output.
"""

from __future__ import annotations

import logging
import math
import os
import subprocess
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import numpy as np
import soundfile as sf

from .export_metadata import Carried, Marker, SourceLink, marker_chunks, plan, smpl_chunk
from .ffmpeg import AUTO, input_args, resolve_ffmpeg
from .riff import RiffError, add_chunks
from .scan import to_os_path

OutputFormat = Literal["wav", "flac", "mp3", "ogg", "opus"]

EXTENSIONS: dict[str, str] = {
    "wav": ".wav",
    "flac": ".flac",
    "mp3": ".mp3",
    "ogg": ".ogg",
    "opus": ".opus",
}

MEDIA_TYPES: dict[str, str] = {
    "wav": "audio/wav",
    "flac": "audio/flac",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
}

#: How each format is named to users.
LABELS: dict[str, str] = {
    "wav": "WAV",
    "flac": "FLAC",
    "mp3": "MP3",
    "ogg": "OGG",
    "opus": "Opus",
}

DEFAULT_BIT_DEPTH = 24
DEFAULT_BITRATE_KBPS = 192

BIT_DEPTHS: dict[str, tuple[int, ...]] = {
    "wav": (16, 24, 32),
    "flac": (16, 24),
}

# kbps; Opus tops out at 256 per channel pair in practice, MP3 at 320.
BITRATES: dict[str, tuple[int, ...]] = {
    "mp3": (128, 192, 256, 320),
    "ogg": (96, 128, 192, 256, 320),
    "opus": (64, 96, 128, 192, 256),
}


#: Output sample rates offered; MP3 stops at 48 kHz, Opus takes only its own rates.
SAMPLE_RATES: tuple[int, ...] = (
    8000,
    16000,
    22050,
    24000,
    32000,
    44100,
    48000,
    88200,
    96000,
    192000,
)
FORMAT_SAMPLE_RATES: dict[str, tuple[int, ...]] = {
    "mp3": (8000, 16000, 22050, 24000, 32000, 44100, 48000),
    "opus": (8000, 16000, 24000, 48000),
}


#: `[output] dither` in config.toml: plain TPDF, or TPDF shaped to push the noise into the
#: least audible band. Shaped at rates up to 48 kHz; above that the resampler falls back to
#: high-passed TPDF.
DitherMode = Literal["tpdf", "noise_shaped"]

_DITHER_METHODS: dict[str, str] = {"tpdf": "triangular", "noise_shaped": "shibata"}


log = logging.getLogger(__name__)


class TranscodeError(Exception):
    """Raised when encoding fails.

    `reason` is the short cause, safe to show any client; the message adds the tool's own output
    (paths, temp names), for logs only."""

    def __init__(self, reason: str, tool_output: str = "") -> None:
        super().__init__(f"{reason}: {tool_output}" if tool_output else reason)
        self.reason = reason


@dataclass(frozen=True)
class EncodeSpec:
    format: OutputFormat = "wav"
    bit_depth: int = 24
    bitrate_kbps: int = 192
    #: Resample to this rate; None keeps the input's.
    sample_rate: int | None = None

    @property
    def extension(self) -> str:
        return EXTENSIONS[self.format]

    @property
    def media_type(self) -> str:
        return MEDIA_TYPES[self.format]

    @property
    def reduces_to_16_bit(self) -> bool:
        return self.format in BIT_DEPTHS and self.bit_depth == 16


def parse_spec(
    fmt: str, bit_depth: int | None, bitrate_kbps: int | None, sample_rate: int | None = None
) -> EncodeSpec:
    """Validate output options; raises ValueError with a user-facing message."""
    f = fmt.strip().lower().lstrip(".")
    if f not in EXTENSIONS:
        raise ValueError(f"Unsupported format: {fmt}")
    if sample_rate is not None:
        rates = FORMAT_SAMPLE_RATES.get(f, SAMPLE_RATES)
        if sample_rate not in rates:
            raise ValueError(f"{f.upper()} supports sample rates {rates} Hz, got {sample_rate}")
    if f in BIT_DEPTHS:
        depth = bit_depth if bit_depth is not None else DEFAULT_BIT_DEPTH
        if depth not in BIT_DEPTHS[f]:
            raise ValueError(f"{f.upper()} supports bit depth {BIT_DEPTHS[f]}, got {depth}")
        return EncodeSpec(format=f, bit_depth=depth, sample_rate=sample_rate)  # type: ignore[arg-type]
    rate = bitrate_kbps if bitrate_kbps is not None else DEFAULT_BITRATE_KBPS
    if rate not in BITRATES[f]:
        raise ValueError(f"{f.upper()} supports bitrates {BITRATES[f]} kbps, got {rate}")
    return EncodeSpec(format=f, bitrate_kbps=rate, sample_rate=sample_rate)  # type: ignore[arg-type]


def _codec_args(spec: EncodeSpec) -> list[str]:
    if spec.format == "wav":
        codec = {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_f32le"}[spec.bit_depth]
        return ["-c:a", codec, "-rf64", "auto", "-f", "wav"]
    if spec.format == "flac":
        fmt = "s16" if spec.bit_depth == 16 else "s32"
        return [
            "-c:a",
            "flac",
            "-sample_fmt",
            fmt,
            "-bits_per_raw_sample",
            str(spec.bit_depth),
            "-compression_level",
            "8",
            "-f",
            "flac",
        ]
    rate = f"{spec.bitrate_kbps}k"
    if spec.format == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", rate, "-f", "mp3"]
    if spec.format == "ogg":
        return ["-c:a", "libvorbis", "-b:a", rate, "-f", "ogg"]
    return ["-c:a", "libopus", "-b:a", rate, "-f", "opus"]


def _resample_args(spec: EncodeSpec, dither: DitherMode) -> list[str]:
    """One resampler step for the rate change and the 16-bit reduction, so the dither is
    applied to the final sample values and nothing converts after it."""
    opts: list[str] = []
    if spec.sample_rate:
        opts.append(f"osr={spec.sample_rate}")
    if spec.reduces_to_16_bit:
        opts += ["osf=s16", f"dither_method={_DITHER_METHODS[dither]}"]
    return ["-af", "aresample=" + ":".join(opts)] if opts else []


#: Wrapped audio added on both sides of a loop before resampling: far longer than the
#: resampler's filter, so neither end of the loop sees an edge.
_LOOP_PAD_FRAMES = 8192


def _resample_loop(src: str | Path, dst: str, rate: int, ffmpeg_bin: str, timeout_s: float) -> None:
    """Resample the loop at `src` to `rate` as a circular signal: padded on both sides with its
    own other end, resampled, then cut back to the nearest whole number of frames. Writes 32-bit
    float to `dst`."""
    audio, in_rate = sf.read(to_os_path(src), dtype="float32", always_2d=True)
    frames = audio.shape[0]
    # A pad that maps to whole output frames, so the cut lands exactly on the loop's start.
    step = in_rate // math.gcd(in_rate, rate)
    pad = step * math.ceil(_LOOP_PAD_FRAMES / step)
    padded = np.pad(audio, ((pad, pad), (0, 0)), mode="wrap")
    tmp_in = f"{dst}.in"
    tmp_out = f"{dst}.out"
    try:
        sf.write(tmp_in, padded, in_rate, subtype="FLOAT", format="RF64")
        cmd = [
            resolve_ffmpeg(ffmpeg_bin),
            *("-nostdin", "-v", "error", "-y", "-i", tmp_in),
            *(
                "-af",
                f"aresample=osr={rate}",
                "-c:a",
                "pcm_f32le",
                "-rf64",
                "auto",
                "-f",
                "wav",
                tmp_out,
            ),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout_s, check=False)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise TranscodeError("The audio could not be resampled", err)
        resampled, _ = sf.read(tmp_out, dtype="float32", always_2d=True)
        start = pad * rate // in_rate
        length = round(frames * rate / in_rate)
        sf.write(dst, resampled[start : start + length], rate, subtype="FLOAT", format="RF64")
    except TranscodeError:
        raise
    except Exception as exc:
        raise TranscodeError("The audio could not be resampled", str(exc)) from exc
    finally:
        for leftover in (tmp_in, tmp_out):
            with suppress(OSError):
                os.unlink(leftover)


def _supported_rate(fmt: str, rate: int) -> int:
    """`rate` if the format takes it, else the format's nearest rate at or above it (else its
    highest), so a loop's forced rate change is made here, circularly, not by the encoder."""
    rates = FORMAT_SAMPLE_RATES.get(fmt)
    if rates is None or rate in rates:
        return rate
    return min((r for r in rates if r >= rate), default=max(rates))


def source_bit_depth(fmt: str, bit_depth: int | None, float_samples: bool) -> int | None:
    """What "Source" bit depth means for `fmt`: the source's depth, or the nearest the format
    takes above it (float and anything over 24 bits: 32 float where the format has it, else
    its highest). None for lossy formats; the default depth for a lossy or unknown source."""
    depths = BIT_DEPTHS.get(fmt)
    if depths is None:
        return None
    if bit_depth is None:
        return DEFAULT_BIT_DEPTH
    if float_samples or bit_depth > 24:
        return 32 if 32 in depths else max(depths)
    return min((d for d in depths if d >= bit_depth), default=max(depths))


def source_outputs(
    sample_rate: int, bit_depth: int | None, float_samples: bool
) -> dict[str, dict[str, int | None]]:
    """Per format, the bit depth and sample rate "Source" turns into for this source."""
    return {
        fmt: {
            "bit_depth": source_bit_depth(fmt, bit_depth, float_samples),
            "sample_rate": _supported_rate(fmt, sample_rate),
        }
        for fmt in EXTENSIONS
    }


def stored_as(
    name: str, sample_rate: int, bit_depth: int | None, float_samples: bool, probed: bool
) -> dict[str, object]:
    """What a file was stored as, and what an export's "Source" bit depth and sample rate turn
    into per format. `kind` is the extension ("WAV", "MP3"), empty when the file was not
    probed or the extension is unusable."""
    kind = Path(name).suffix.lstrip(".").upper()
    return {
        "kind": kind if probed and kind.isascii() and kind.isalnum() and len(kind) <= 5 else "",
        "sample_rate": sample_rate,
        "bit_depth": bit_depth,
        "float": float_samples,
        "outputs": source_outputs(sample_rate, bit_depth, float_samples),
    }


#: Most encoded bytes per byte of source, and the floor for small sources. Real conversions stay
#: far below the ratio (8-bit 8 kHz mono to 32-bit 192 kHz is 96x); a crafted header with a tiny
#: rate in a small file is what reaches it.
OUTPUT_RATIO_CAP = 128
OUTPUT_FLOOR_BYTES = 512 * 1024 * 1024


def output_cap(src: str | Path) -> int:
    """The most bytes an encode of `src` may write (see `OUTPUT_RATIO_CAP`)."""
    try:
        size = os.path.getsize(to_os_path(src))
    except OSError:
        size = 0
    return max(OUTPUT_FLOOR_BYTES, OUTPUT_RATIO_CAP * size)


def transcode_file(
    src: str | Path,
    dst: str | Path,
    spec: EncodeSpec,
    ffmpeg_bin: str = AUTO,
    timeout_s: float = 300.0,
    dither: DitherMode = "tpdf",
    source: SourceLink | None = None,
    markers: list[Marker] | None = None,
) -> None:
    """Encode the WAV at `src` into `dst` (overwritten) per `spec`; a 16-bit target is dithered.
    With `source`, the source's metadata is carried over and a loop gets its loop points
    (ADR 0027). `markers` (WAV only) become cue points. A loop changing rate is resampled
    circularly, so its seam stays clean."""
    if markers and spec.format != "wav":
        raise ValueError("Markers can only be written into WAV")
    if source is not None and source.loop:
        try:
            in_rate = int(sf.info(to_os_path(src)).samplerate)
        except Exception as exc:
            raise TranscodeError("The audio could not be read", str(exc)) from exc
        out_rate = spec.sample_rate or _supported_rate(spec.format, in_rate)
        if in_rate != out_rate:
            tmp = f"{to_os_path(dst)}.{os.getpid()}.loop.tmp"
            try:
                _resample_loop(src, tmp, out_rate, ffmpeg_bin, timeout_s)
                ratio = out_rate / in_rate
                scaled = [Marker(round(m.at * ratio), m.label) for m in markers or []]
                transcode_file(
                    tmp,
                    dst,
                    replace(spec, sample_rate=None),
                    ffmpeg_bin,
                    timeout_s,
                    dither,
                    source,
                    scaled or None,
                )
            finally:
                with suppress(OSError):
                    os.unlink(tmp)
            return
    out_cap = output_cap(src)
    try:
        carried = plan(source, src, spec.sample_rate)
    except Exception:
        # Unreadable source metadata never fails an export: carry none, keep the loop points.
        log.warning("Could not read the source's metadata; exporting without it", exc_info=True)
        carried = Carried(None, None, {}, bool(source and source.loop))
    tag_args: list[str] = []
    if spec.format != "wav":
        for key, value in carried.text_tags.items():
            tag_args += ["-metadata", f"{key}={value}"]
    cmd = [
        resolve_ffmpeg(ffmpeg_bin),
        "-nostdin",
        "-v",
        "error",
        "-y",
        *input_args(to_os_path(src)),
        "-vn",
        "-map_metadata",
        "-1",
        *_resample_args(spec, dither),
        *tag_args,
        *_codec_args(spec),
        *("-fs", str(out_cap)),
        to_os_path(dst),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout_s, check=False)
    except Exception as exc:
        raise TranscodeError("The audio could not be encoded", str(exc)) from exc
    if proc.returncode != 0:
        stderr_txt = proc.stderr.decode("utf-8", errors="replace").strip()
        raise TranscodeError("The audio could not be encoded", stderr_txt)
    if os.path.getsize(to_os_path(dst)) >= out_cap:
        # ffmpeg stopped at the cap: never hand out a cut-off file.
        raise TranscodeError("The encoded audio would be far larger than its source")
    if spec.format != "wav":
        return
    chunks: list[tuple[bytes, bytes]] = []
    if carried.bext:
        chunks.append((b"bext", carried.bext))
    if carried.ixml:
        chunks.append((b"iXML", carried.ixml))
    try:
        if carried.loop:
            chunks.append((b"smpl", smpl_chunk(dst)))
        if markers:
            src_rate = sf.info(to_os_path(src)).samplerate
            frames = sf.info(to_os_path(dst)).frames
            rate = spec.sample_rate or src_rate
            chunks += marker_chunks(markers, rate / src_rate, frames)
        add_chunks(dst, chunks)
    except (OSError, RuntimeError, RiffError) as exc:
        raise TranscodeError("The metadata could not be written", str(exc)) from exc
