"""Analysis commands: what a sound measures, for agents that cannot hear it.

`analyze` measures a sound, or a chain's output without writing a file, with the measurements
in `backend/analysis.py`. It reads only: no file is written and the library is not changed, so a
remote (read-only) client may run it, on library sounds only.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .commands import CommandContext, CommandError, SoundRef, command
from .commands_fx import RegionParams, _decode, _run_chain, _source_path, load_chain

AnalysisField = Literal[
    "format", "levels", "loudness", "silence", "stereo", "spectrum", "onsets", "pitch"
]
ALL_FIELDS: tuple[AnalysisField, ...] = (
    "format",
    "levels",
    "loudness",
    "silence",
    "stereo",
    "spectrum",
    "onsets",
    "pitch",
)


class AnalyzeParams(RegionParams):
    sound: SoundRef = Field(
        min_length=1,
        description="A file_id, an indexed path or any audio file (a remote client: library "
        "sounds only).",
    )
    chain: str | dict[str, Any] | None = Field(
        default=None,
        description="A chain file's path, or the chain itself: measure its output instead of "
        "the sound, without writing a file. Use it to check a chain before fx_render or fx_apply.",
    )
    fields: list[AnalysisField] | None = Field(
        default=None,
        min_length=1,
        description="Which measurements to return: format, levels, loudness, silence, stereo, "
        "spectrum, onsets, pitch. Default: all.",
    )


class FormatInfo(BaseModel):
    container: str = Field(description="The file's container, as probed.")
    codec: str
    sample_rate: int
    channels: int
    bit_depth: int | None = Field(description="Bits per sample; null for a lossy file.")
    float_samples: bool
    duration_s: float = Field(description="The whole file's length.")


class LevelsInfo(BaseModel):
    peak_dbfs: float = Field(description="Highest sample level.")
    true_peak_dbtp: float = Field(description="Highest level between samples (oversampled).")
    rms_dbfs: float = Field(description="Average level (RMS over all channels).")
    crest_factor_db: float = Field(description="Peak minus RMS: high for hits, low for drones.")
    dc_offset_percent: float = Field(
        description="Largest channel offset from zero, % of full scale."
    )
    clipped_samples: int = Field(description="Samples in runs of 3 or more at full scale.")


class LoudnessInfo(BaseModel):
    integrated_lufs: float | None = Field(
        description="Programme loudness (ITU-R BS.1770, gated); null when below -70 LUFS."
    )
    momentary_max_lufs: float | None = Field(description="Loudest 400 ms.")
    short_term_max_lufs: float | None = Field(description="Loudest 3 s.")
    loudness_range_lu: float | None = Field(
        description="Loudness range (EBU R 128): how much the loudness varies; null under 3 s."
    )


class SilenceInfo(BaseModel):
    silent: bool = Field(description="Nothing reaches -50 dBFS.")
    leading_silence_s: float = Field(description="Time before the first sample over -50 dBFS.")
    trailing_silence_s: float = Field(description="Time after the last sample over -50 dBFS.")
    noise_floor_dbfs: float | None = Field(
        description="Level of the quietest parts (10th percentile of 50 ms windows, digital "
        "silence left out); null when all of it is digital silence."
    )


class StereoInfo(BaseModel):
    correlation: float | None = Field(
        description="1: the same in both channels; 0: unrelated; below 0: out of phase, which "
        "cancels in mono. Null when a channel is silent."
    )
    balance_db: float = Field(description="Left level minus right level.")
    mono_level_change_db: float = Field(
        description="Level change when folded to mono: 0 for identical channels, about -3 for "
        "unrelated ones, far below for out-of-phase content."
    )
    identical_channels: bool = Field(description="Both channels hold the same samples.")


class BandInfo(BaseModel):
    name: str
    low_hz: float
    high_hz: float
    level_db: float = Field(description="The band's energy against the whole sound's (<= 0).")


class SpectrumInfo(BaseModel):
    centroid_hz: float | None = Field(description="Brightness: the spectrum's centre of mass.")
    rolloff_hz: float | None = Field(description="85% of the energy lies below this.")
    flatness: float | None = Field(description="0 for a pure tone up to 1 for white noise.")
    bands: list[BandInfo]


class OnsetsInfo(BaseModel):
    count: int = Field(description="Events found (hits, steps, syllables).")
    times_s: list[float] = Field(description="Their start times, about 20 ms precise; at most 200.")


class PitchInfo(BaseModel):
    pitched_share: float = Field(description="Share of the audible frames with a clear pitch.")
    pitch_hz: float | None = Field(
        description="The dominant pitch (median of the pitched frames); null when under 20% "
        "of the frames are pitched (noise, impacts)."
    )
    note: str | None = Field(description="The nearest note, A4 = 440 Hz.")
    cents: float | None = Field(description="How far the pitch is from that note.")


class AnalyzeResult(BaseModel):
    source: str
    source_file_id: str | None = Field(description="Set when the sound is in the library.")
    chain_applied: bool = Field(description="The measurements are of the chain's output.")
    start_s: float = Field(description="Start of the part measured, in the sound.")
    duration_s: float = Field(description="Length of the part measured.")
    sample_rate: int
    channels: int = Field(description="Channels of the audio measured.")
    format: FormatInfo | None = None
    levels: LevelsInfo | None = None
    loudness: LoudnessInfo | None = None
    silence: SilenceInfo | None = None
    stereo: StereoInfo | None = Field(default=None, description="Two-channel sounds only.")
    spectrum: SpectrumInfo | None = None
    onsets: OnsetsInfo | None = None
    pitch: PitchInfo | None = None


@command("analyze", AnalyzeParams, AnalyzeResult)
def analyze(ctx: CommandContext, p: AnalyzeParams) -> AnalyzeResult:
    """Measure a sound, or a chain's output without writing a file: format, peak and true peak,
    RMS, loudness (integrated, short-term, range), silence at the ends, noise floor, stereo
    image, spectrum and bands, onsets and pitch. Pick some with `fields`."""
    from .analysis import levels, loudness, onsets, pitch, silence, spectrum, stereo
    from .fx.chain import clamp_region
    from .fx.region import resolve_region

    chain = load_chain(p.chain, files=not ctx.library_only) if p.chain is not None else None
    source, fid = _source_path(ctx, p.sound)
    audio, probe = _decode(ctx, source)
    sr = probe.sample_rate
    try:
        span = resolve_region(audio, sr, p.start, p.end, p.trim_silence)
    except ValueError as exc:
        raise CommandError("invalid_argument", f"{Path(source).name}: {exc}") from exc
    start, end = clamp_region(span, int(audio.shape[1]))
    if chain is not None:
        region_chain = chain.model_copy(update={"region": span})
        audio = _run_chain(ctx, region_chain, audio, sr, Path(source).name)
    elif span is not None:
        audio = audio[:, start:end]

    want = set(p.fields or ALL_FIELDS)
    out = AnalyzeResult(
        source=source,
        source_file_id=fid,
        chain_applied=chain is not None,
        start_s=round(start / sr, 4),
        duration_s=round(int(audio.shape[1]) / sr, 4),
        sample_rate=sr,
        channels=int(audio.shape[0]),
    )
    if "format" in want:
        out.format = FormatInfo(
            container=probe.format_name,
            codec=probe.codec_name,
            sample_rate=probe.sample_rate,
            channels=probe.channels,
            bit_depth=probe.bit_depth,
            float_samples=probe.float_samples,
            duration_s=round(float(probe.duration_s), 4),
        )
    if "levels" in want:
        out.levels = LevelsInfo.model_validate(asdict(levels(audio, sr)))
    if "loudness" in want:
        out.loudness = LoudnessInfo.model_validate(asdict(loudness(audio, sr)))
    if "silence" in want:
        out.silence = SilenceInfo.model_validate(asdict(silence(audio, sr)))
    if "stereo" in want:
        st = stereo(audio)
        out.stereo = StereoInfo.model_validate(asdict(st)) if st is not None else None
    if "spectrum" in want:
        out.spectrum = SpectrumInfo.model_validate(asdict(spectrum(audio, sr)))
    if "onsets" in want:
        out.onsets = OnsetsInfo.model_validate(asdict(onsets(audio, sr)))
    if "pitch" in want:
        out.pitch = PitchInfo.model_validate(asdict(pitch(audio, sr)))
    return out
