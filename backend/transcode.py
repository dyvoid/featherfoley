"""Encode Studio output to the format chosen in the Save / Download dialog.

The browser always sends a lossless WAV; ffmpeg (bundled, ADR 0012) writes the requested
format, so the web app needs no encoders. Every reduction to 16-bit is dithered here, and only
here (ADR 0026), so the Studio, the CLI and MCP all get the same output.
"""

from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import soundfile as sf

from .export_metadata import Carried, Marker, SourceLink, marker_chunks, plan, smpl_chunk
from .ffmpeg import AUTO, resolve_ffmpeg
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
    pass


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
        depth = bit_depth if bit_depth is not None else 24
        if depth not in BIT_DEPTHS[f]:
            raise ValueError(f"{f.upper()} supports bit depth {BIT_DEPTHS[f]}, got {depth}")
        return EncodeSpec(format=f, bit_depth=depth, sample_rate=sample_rate)  # type: ignore[arg-type]
    rate = bitrate_kbps if bitrate_kbps is not None else 192
    if rate not in BITRATES[f]:
        raise ValueError(f"{f.upper()} supports bitrates {BITRATES[f]} kbps, got {rate}")
    return EncodeSpec(format=f, bitrate_kbps=rate, sample_rate=sample_rate)  # type: ignore[arg-type]


def _codec_args(spec: EncodeSpec) -> list[str]:
    if spec.format == "wav":
        codec = {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_f32le"}[spec.bit_depth]
        return ["-c:a", codec, "-f", "wav"]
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
    (ADR 0027). `markers` (WAV only) become cue points."""
    if markers and spec.format != "wav":
        raise ValueError("Markers can only be written into WAV")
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
        "-i",
        to_os_path(src),
        "-vn",
        "-map_metadata",
        "-1",
        *_resample_args(spec, dither),
        *tag_args,
        *_codec_args(spec),
        to_os_path(dst),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout_s, check=False)
    except Exception as exc:
        raise TranscodeError(f"ffmpeg invocation failed: {exc}") from exc
    if proc.returncode != 0:
        stderr_txt = proc.stderr.decode("utf-8", errors="replace").strip()
        raise TranscodeError(f"ffmpeg exited with {proc.returncode}: {stderr_txt}")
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
        raise TranscodeError(f"Writing metadata failed: {exc}") from exc
