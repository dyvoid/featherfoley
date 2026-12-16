"""Audio decoding (ffmpeg) and probing (in-process, or ffprobe when configured), ADR 0012."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import soundfile as sf
from tinytag import TinyTag

from .ffmpeg import AUTO, INPUT_FORMATS, input_args, resolve_ffmpeg, resolve_ffprobe
from .scan import to_os_path

TARGET_SAMPLE_RATE = 48000


@dataclass
class ProbeInfo:
    format_name: str
    codec_name: str
    duration_s: float
    sample_rate: int
    channels: int
    tags: dict[str, str] = field(default_factory=dict)
    #: Bits per sample of a PCM or lossless stream; None for lossy or unknown.
    bit_depth: int | None = None
    #: The samples are floating point (bit_depth 32 or 64).
    float_samples: bool = False


@dataclass
class DecodedAudio:
    samples: npt.NDArray[np.float32]
    sample_rate: int
    probe: ProbeInfo


class DecodeError(RuntimeError):
    """Raised when ffprobe or ffmpeg fails to decode an audio file.

    `reason` is the short cause, safe to show any client; the message adds the tool's own output
    (paths, temp names), for logs and the local CLI only."""

    def __init__(self, reason: str, tool_output: str = "") -> None:
        super().__init__(f"{reason}: {tool_output}" if tool_output else reason)
        self.reason = reason


#: Stream shapes a file may declare. Outside them a tiny file decodes to gigabytes (a 1 Hz rate
#: resampled to 48 kHz) or is not real audio, so it is refused before decoding.
MIN_SAMPLE_RATE = 1000
MAX_SAMPLE_RATE = 768000
MAX_CHANNELS = 32

#: Most decoded bytes per byte of file, and the floor for small files: a file is refused once it
#: decodes to more than both. Real audio stays below the ratio (low-bitrate Opus at 48 kHz mono is
#: about 250x; minutes of digital silence in Ogg Vorbis reach about 2000x); a crafted file far
#: exceeds it.
DECODE_RATIO_CAP = 4096
DECODE_FLOOR_BYTES = 64 * 1024 * 1024


def _check_shape(sample_rate: int, channels: int) -> None:
    if not MIN_SAMPLE_RATE <= sample_rate <= MAX_SAMPLE_RATE:
        raise DecodeError(f"Unsupported sample rate: {sample_rate} Hz")
    if not 1 <= channels <= MAX_CHANNELS:
        raise DecodeError(f"Unsupported channel count: {channels}")


def decode_cap(path: str | Path) -> int:
    """The most bytes a decode of `path` may produce (see `DECODE_RATIO_CAP`)."""
    try:
        size = os.path.getsize(to_os_path(path))
    except OSError:
        size = 0
    return max(DECODE_FLOOR_BYTES, DECODE_RATIO_CAP * size)


def probe_audio(path: str | Path, ffprobe_bin: str = AUTO, timeout_s: float = 30.0) -> ProbeInfo:
    """Duration, rate, channels, codec and container tags. In-process by default; ffprobe when
    `[paths] ffprobe` names one that exists."""
    exe = resolve_ffprobe(ffprobe_bin)
    if exe is None:
        return _probe_in_process(path)
    return _probe_ffprobe(path, exe, timeout_s)


#: libsndfile subtypes as ffmpeg codec names (what ffprobe reported, and what the stored
#: `format` column and the browser-transcode rules use). "{e}" is the byte order.
_SF_CODECS: dict[str, str] = {
    "PCM_S8": "pcm_s8",
    "PCM_U8": "pcm_u8",
    "PCM_16": "pcm_s16{e}",
    "PCM_24": "pcm_s24{e}",
    "PCM_32": "pcm_s32{e}",
    "FLOAT": "pcm_f32{e}",
    "DOUBLE": "pcm_f64{e}",
    "ULAW": "pcm_mulaw",
    "ALAW": "pcm_alaw",
    "IMA_ADPCM": "adpcm_ima_wav",
    "MS_ADPCM": "adpcm_ms",
    "GSM610": "gsm_ms",
    "FLAC": "flac",
    "VORBIS": "vorbis",
    "OPUS": "opus",
    "MPEG_LAYER_I": "mp1",
    "MPEG_LAYER_II": "mp2",
    "MPEG_LAYER_III": "mp3",
    "ALAC_16": "alac",
    "ALAC_20": "alac",
    "ALAC_24": "alac",
    "ALAC_32": "alac",
}

#: libsndfile subtypes as (bits per sample, floating point); lossy subtypes are absent.
_SF_DEPTHS: dict[str, tuple[int, bool]] = {
    "PCM_S8": (8, False),
    "PCM_U8": (8, False),
    "PCM_16": (16, False),
    "PCM_24": (24, False),
    "PCM_32": (32, False),
    "FLOAT": (32, True),
    "DOUBLE": (64, True),
    "ALAC_16": (16, False),
    "ALAC_20": (20, False),
    "ALAC_24": (24, False),
    "ALAC_32": (32, False),
}

#: Lossless codecs whose depth ffprobe reports as bits_per_raw_sample.
_LOSSLESS_CODECS = frozenset({"flac", "alac", "wavpack", "ape", "tta"})

#: Codec by extension when libsndfile cannot read the file (M4A, AAC, WMA). A WAV it cannot
#: read is an unusual codec: "unknown", which the browser-transcode rules treat as unplayable.
_EXT_CODECS: dict[str, str] = {
    "m4a": "aac",
    "aac": "aac",
    "wma": "wmav2",
    "mp3": "mp3",
    "ogg": "vorbis",
    "opus": "opus",
    "flac": "flac",
}

#: tinytag field names that differ from ffprobe's (stored tags keep ffprobe's names).
_TAG_NAMES: dict[str, str] = {
    "year": "date",
    "albumartist": "album_artist",
    "encoder_settings": "encoder",
    "encoded_by": "encoder",
    "isft": "encoder",
}

#: tinytag's stream facts, not tags.
_NOT_TAGS: set[str] = {
    "filename",
    "filesize",
    "mime_type",
    "is_lossless",
    "duration",
    "channels",
    "bitrate",
    "bitdepth",
    "samplerate",
    "track_total",
    "disc_total",
}


def _container_name(path: str | Path, codec: str) -> str:
    container = Path(str(path)).suffix.lstrip(".").lower() or codec
    return f"{container}/{codec}" if codec and codec != container else container


def _tinytag_tags(tag: TinyTag) -> dict[str, str]:
    """Container tags under ffprobe's names. tinytag marks a second value for a field with a
    leading underscore ("_comment"); it is kept only when the plain field is missing."""
    tags: dict[str, str] = {}
    fields = tag.as_dict()
    for key in sorted(fields, key=lambda k: k.startswith("_")):
        if key in _NOT_TAGS:
            continue
        name = _TAG_NAMES.get(key.lstrip("_"), key.lstrip("_"))
        if name in tags:
            continue
        value = fields[key]
        values = value if isinstance(value, list) else [value]
        text = "; ".join(str(v).strip() for v in values if isinstance(v, (str, int, float)))
        if text.strip():
            tags[name] = text.strip()
    return tags


def _probe_in_process(path: str | Path) -> ProbeInfo:
    """libsndfile for the stream (exact subtype), tinytag for tags and for formats libsndfile
    does not read (M4A, AAC, WMA)."""
    os_path = to_os_path(path)
    ext = Path(str(path)).suffix.lstrip(".").lower()
    info = None
    try:
        info = sf.info(os_path)
    except Exception:
        info = None
    tag: TinyTag | None
    try:
        tag = TinyTag.get(os_path)
    except Exception:
        tag = None
    if info is None and tag is None:
        raise DecodeError("Not a readable audio file")

    if info is not None:
        endian = "be" if info.format in ("AIFF", "CAF") and info.endian != "LITTLE" else "le"
        depth = _SF_DEPTHS.get(info.subtype)
        # FLAC reports its bit depth as the subtype (PCM_16); the codec is FLAC whatever it is.
        subtype = "FLAC" if info.format == "FLAC" else info.subtype
        codec = _SF_CODECS.get(subtype, subtype.lower()).format(e=endian)
        sample_rate = int(info.samplerate)
        channels = int(info.channels)
        duration_s = float(info.frames) / sample_rate if sample_rate > 0 else 0.0
    else:
        assert tag is not None
        # tinytag reports a depth only for lossless streams it reads (ALAC in M4A).
        bits = getattr(tag, "bitdepth", None)
        depth = (int(bits), False) if isinstance(bits, int) and bits > 0 else None
        codec = _EXT_CODECS.get(ext, "unknown")
        sample_rate = int(tag.samplerate or TARGET_SAMPLE_RATE)
        channels = int(tag.channels or 1)
        duration_s = float(tag.duration or 0.0)

    sample_rate = sample_rate if sample_rate > 0 else TARGET_SAMPLE_RATE
    channels = max(1, channels)
    _check_shape(sample_rate, channels)
    return ProbeInfo(
        format_name=_container_name(path, codec),
        codec_name=codec,
        duration_s=max(0.0, duration_s),
        sample_rate=sample_rate,
        channels=channels,
        tags=_tinytag_tags(tag) if tag is not None else {},
        bit_depth=depth[0] if depth else None,
        float_samples=bool(depth and depth[1]),
    )


def _ffprobe_depth(stream: dict[str, Any], codec: str) -> tuple[int, bool] | None:
    """(bits per sample, floating point) of a PCM or lossless stream, else None."""
    m = re.fullmatch(r"pcm_([suf])(\d+)(?:le|be)?(?:_planar)?", codec)
    if m:
        return int(m.group(2)), m.group(1) == "f"
    if codec in _LOSSLESS_CODECS:
        try:
            bits = int(stream.get("bits_per_raw_sample") or 0)
        except (TypeError, ValueError):
            bits = 0
        return (bits, False) if bits > 0 else None
    return None


def _probe_ffprobe(path: str | Path, ffprobe_bin: str, timeout_s: float) -> ProbeInfo:
    os_path = to_os_path(path)
    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        INPUT_FORMATS,
        os_path,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except Exception as exc:
        raise DecodeError("The audio could not be read", str(exc)) from exc

    if proc.returncode != 0:
        stderr_txt = proc.stderr.decode("utf-8", errors="replace").strip()
        raise DecodeError("The audio could not be read", stderr_txt)

    try:
        payload: dict[str, Any] = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except Exception as exc:
        raise DecodeError("The audio could not be read", str(exc)) from exc

    fmt = payload.get("format") or {}
    streams = payload.get("streams") or []
    audio_stream: dict[str, Any] = {}
    for st in streams:
        if st.get("codec_type") == "audio":
            audio_stream = st
            break
    if not audio_stream and streams:
        audio_stream = streams[0]
    if not audio_stream and not fmt:
        raise DecodeError("No audio streams or format info found")

    raw_format = str(fmt.get("format_name") or "").split(",")[0].strip().lower()
    codec = str(audio_stream.get("codec_name") or raw_format or "unknown").lower()
    ext = Path(str(path)).suffix.lstrip(".").lower()
    container = ext or raw_format or codec

    dur_raw = audio_stream.get("duration") or fmt.get("duration") or 0.0
    try:
        duration_s = float(dur_raw)
        if not math.isfinite(duration_s) or duration_s < 0:
            duration_s = 0.0
    except (TypeError, ValueError):
        duration_s = 0.0

    try:
        sample_rate = int(audio_stream.get("sample_rate") or TARGET_SAMPLE_RATE)
        if sample_rate <= 0:
            sample_rate = TARGET_SAMPLE_RATE
    except (TypeError, ValueError):
        sample_rate = TARGET_SAMPLE_RATE

    try:
        channels = int(audio_stream.get("channels") or 1)
        if channels < 1:
            channels = 1
    except (TypeError, ValueError):
        channels = 1

    depth = _ffprobe_depth(audio_stream, codec)
    _check_shape(sample_rate, channels)

    tags: dict[str, str] = {}
    for source in (fmt.get("tags"), audio_stream.get("tags")):
        if isinstance(source, dict):
            for k, v in source.items():
                if v is not None and str(v).strip():
                    tags[str(k)] = str(v).strip()

    return ProbeInfo(
        format_name=f"{container}/{codec}" if codec and codec != container else container,
        codec_name=codec,
        duration_s=duration_s,
        sample_rate=sample_rate,
        channels=channels,
        tags=tags,
        bit_depth=depth[0] if depth else None,
        float_samples=bool(depth and depth[1]),
    )


def _run_capped(cmd: list[str], max_bytes: int, timeout_s: float) -> tuple[int, bytes, bytes]:
    """Run `cmd`, keeping at most `max_bytes` of its stdout: past that it is killed and the
    decode refused, so a file that expands without bound never fills memory."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except Exception as exc:
        raise DecodeError("The audio could not be decoded", str(exc)) from exc
    assert proc.stdout is not None and proc.stderr is not None
    stderr = proc.stderr
    err_chunks: list[bytes] = []

    def _drain() -> None:
        err_chunks.append(stderr.read())

    drain = threading.Thread(target=_drain, daemon=True)
    drain.start()
    timed_out = threading.Event()

    def _expire() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(timeout_s, _expire)
    timer.start()
    out = bytearray()
    try:
        while chunk := proc.stdout.read(1 << 20):
            out += chunk
            if len(out) > max_bytes:
                proc.kill()
                raise DecodeError("The audio decodes to more data than its file size allows")
        proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        drain.join(timeout=5)
        stderr.close()
    if timed_out.is_set():
        raise DecodeError(f"Decoding took longer than {timeout_s:g} s")
    return proc.returncode, bytes(out), b"".join(err_chunks)


def _decode_f32(
    path: str | Path,
    channels: int,
    sample_rate: int,
    ffmpeg_bin: str,
    timeout_s: float,
    max_bytes: int | None = None,
) -> npt.NDArray[np.float32]:
    """Decode with ffmpeg to interleaved float32 at `channels` x `sample_rate`, refusing more
    than `max_bytes` of output (default: `decode_cap`)."""
    _check_shape(sample_rate, channels)
    os_path = to_os_path(path)
    cmd = [
        resolve_ffmpeg(ffmpeg_bin),
        "-nostdin",
        "-v",
        "error",
        *input_args(os_path),
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "-acodec",
        "pcm_f32le",
        "pipe:1",
    ]
    cap = decode_cap(path) if max_bytes is None else max_bytes
    returncode, buf, stderr = _run_capped(cmd, cap, timeout_s)

    if returncode != 0:
        stderr_txt = stderr.decode("utf-8", errors="replace").strip()
        raise DecodeError("The audio could not be decoded", stderr_txt)

    frame_bytes = 4 * channels
    n_bytes = (len(buf) // frame_bytes) * frame_bytes
    if n_bytes == 0:
        stderr_txt = stderr.decode("utf-8", errors="replace").strip()
        raise DecodeError("The file holds no audio", stderr_txt)

    samples = np.frombuffer(buf[:n_bytes], dtype="<f4").astype(np.float32, copy=True)
    if not np.all(np.isfinite(samples)):
        samples = np.nan_to_num(samples, nan=0.0, posinf=1.0, neginf=-1.0)
    return samples


def decode_audio_pcm(
    path: str | Path,
    ffmpeg_bin: str = AUTO,
    target_sr: int = TARGET_SAMPLE_RATE,
    timeout_s: float = 120.0,
) -> npt.NDArray[np.float32]:
    """Mono float32 at `target_sr`, as the indexer analyses and embeds it."""
    return _decode_f32(path, 1, target_sr, ffmpeg_bin, timeout_s)


def decode_audio_planar(
    path: str | Path,
    ffmpeg_bin: str = AUTO,
    ffprobe_bin: str = AUTO,
    timeout_s: float = 600.0,
) -> tuple[npt.NDArray[np.float32], int]:
    """Every channel at the file's own rate, shaped (channels, frames), for the Studio."""
    planar, probe = decode_audio_planar_probed(path, ffmpeg_bin, ffprobe_bin, timeout_s)
    return planar, probe.sample_rate


def decode_audio_planar_probed(
    path: str | Path,
    ffmpeg_bin: str = AUTO,
    ffprobe_bin: str = AUTO,
    timeout_s: float = 600.0,
    max_bytes: int | None = None,
) -> tuple[npt.NDArray[np.float32], ProbeInfo]:
    """`decode_audio_planar`, with the probe that describes the file (rate, bit depth). At most
    `max_bytes` of decoded audio (default: `decode_cap`)."""
    probe = probe_audio(path, ffprobe_bin=ffprobe_bin)
    channels = max(1, probe.channels)
    interleaved = _decode_f32(path, channels, probe.sample_rate, ffmpeg_bin, timeout_s, max_bytes)
    planar = np.ascontiguousarray(interleaved.reshape(-1, channels).T)
    return planar, probe


def decode_file(
    path: str | Path,
    ffmpeg_bin: str = AUTO,
    ffprobe_bin: str = AUTO,
    target_sr: int = TARGET_SAMPLE_RATE,
) -> DecodedAudio:
    probe = probe_audio(path, ffprobe_bin=ffprobe_bin)
    samples = decode_audio_pcm(path, ffmpeg_bin=ffmpeg_bin, target_sr=target_sr)
    actual_dur = float(samples.shape[0]) / float(target_sr)
    if actual_dur > 0:
        probe.duration_s = actual_dur
    return DecodedAudio(samples=samples, sample_rate=target_sr, probe=probe)
