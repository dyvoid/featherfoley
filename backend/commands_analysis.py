"""Analysis commands: what a sound measures, for agents that cannot hear it.

`analyze` measures a sound, or a chain's output without writing a file, with the measurements
in `backend/analysis.py`. It reads only: no file is written and the library is not changed, so a
remote (read-only) client may run it, on library sounds only.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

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
    compare: bool = Field(
        default=False,
        description="With a chain: also measure the sound before the chain (`before`) and "
        "report what the chain changed (`change`): level, loudness, length, bands, clipping.",
    )

    @model_validator(mode="after")
    def _compare_needs_a_chain(self) -> AnalyzeParams:
        if self.compare and self.chain is None:
            raise ValueError("compare needs a chain")
        return self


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


class Measurements(BaseModel):
    """The measurements asked for; a group left out of `fields` is null."""

    levels: LevelsInfo | None = None
    loudness: LoudnessInfo | None = None
    silence: SilenceInfo | None = None
    stereo: StereoInfo | None = Field(default=None, description="Two-channel sounds only.")
    spectrum: SpectrumInfo | None = None
    onsets: OnsetsInfo | None = None
    pitch: PitchInfo | None = None


class BandChange(BaseModel):
    name: str
    change_db: float = Field(description="How much louder (+) or quieter (-) the band got.")


class ChainChange(BaseModel):
    """What the chain did to the sound: its output against its input."""

    duration_change_s: float
    peak_change_db: float
    true_peak_change_db: float
    rms_change_db: float
    integrated_change_lu: float | None = Field(
        description="Null when either side is below the loudness gate."
    )
    loudness_range_change_lu: float | None
    clipped_samples_added: int = Field(
        description="Clipped samples in the output, minus the input's."
    )
    centroid_change_hz: float | None = Field(description="Brighter (+) or darker (-).")
    bands: list[BandChange]


class AnalyzeResult(Measurements):
    source: str
    source_file_id: str | None = Field(description="Set when the sound is in the library.")
    chain_applied: bool = Field(description="The measurements are of the chain's output.")
    start_s: float = Field(description="Start of the part measured, in the sound.")
    duration_s: float = Field(description="Length of the part measured.")
    sample_rate: int
    channels: int = Field(description="Channels of the audio measured.")
    format: FormatInfo | None = Field(default=None, description="The sound's file.")
    before: Measurements | None = Field(
        default=None, description="With compare: the same measurements before the chain."
    )
    change: ChainChange | None = Field(
        default=None, description="With compare: what the chain changed."
    )
    warnings: list[str] = Field(
        default_factory=list, description="Clipping and other problems with the audio measured."
    )


def _measure(audio: Any, sr: int, want: set[str]) -> Measurements:
    from .analysis import levels, loudness, onsets, pitch, silence, spectrum, stereo

    out = Measurements()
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


def _diff(a: float | None, b: float | None, digits: int = 2) -> float | None:
    return round(b - a, digits) if a is not None and b is not None else None


#: What `change` is computed from, measured on both sides whatever `fields` asks for.
CHANGE_FIELDS = frozenset({"levels", "loudness", "spectrum"})


def _change(
    before: Measurements, after: Measurements, len_in: float, len_out: float
) -> ChainChange:
    bl, al = before.levels, after.levels
    bd, ad = before.loudness, after.loudness
    bs, as_ = before.spectrum, after.spectrum
    assert bl and al and bd and ad and bs and as_
    # Band levels are shares of the whole; add the overall level to compare them across sides.
    bands = [
        BandChange(
            name=b.name, change_db=round((a.level_db + al.rms_dbfs) - (b.level_db + bl.rms_dbfs), 2)
        )
        for b, a in zip(bs.bands, as_.bands, strict=True)
    ]
    return ChainChange(
        duration_change_s=round(len_out - len_in, 4),
        peak_change_db=round(al.peak_dbfs - bl.peak_dbfs, 2),
        true_peak_change_db=round(al.true_peak_dbtp - bl.true_peak_dbtp, 2),
        rms_change_db=round(al.rms_dbfs - bl.rms_dbfs, 2),
        integrated_change_lu=_diff(bd.integrated_lufs, ad.integrated_lufs),
        loudness_range_change_lu=_diff(bd.loudness_range_lu, ad.loudness_range_lu),
        clipped_samples_added=al.clipped_samples - bl.clipped_samples,
        centroid_change_hz=_diff(bs.centroid_hz, as_.centroid_hz, 1),
        bands=bands,
    )


def _keep(m: Measurements, want: set[str]) -> Measurements:
    """`m` with only the groups in `want`."""
    return m.model_copy(update={f: None for f in Measurements.model_fields if f not in want})


@command("analyze", AnalyzeParams, AnalyzeResult)
def analyze(ctx: CommandContext, p: AnalyzeParams) -> AnalyzeResult:
    """Measure a sound, or a chain's output without writing a file: format, peak and true peak,
    RMS, loudness (integrated, short-term, range), silence at the ends, noise floor, stereo
    image, spectrum and bands, onsets and pitch. Pick some with `fields`. With a chain and
    `compare`, also what the chain changed: try a chain this way before writing with fx_render
    or fx_apply."""
    from .analysis import level_warnings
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
    want: set[str] = set(p.fields or ALL_FIELDS)
    measure = want | CHANGE_FIELDS if p.compare else want
    before: Measurements | None = None
    change: ChainChange | None = None
    if chain is not None:
        if p.compare:
            before = _measure(audio[:, start:end], sr, measure)
        region_chain = chain.model_copy(update={"region": span})
        audio = _run_chain(ctx, region_chain, audio, sr, Path(source).name)
    elif span is not None:
        audio = audio[:, start:end]
    after = _measure(audio, sr, measure)
    if before is not None:
        change = _change(before, after, (end - start) / sr, int(audio.shape[1]) / sr)
    warnings: list[str] = []
    if after.levels is not None:
        lv = after.levels
        warnings = level_warnings(lv.peak_dbfs, lv.true_peak_dbtp, lv.clipped_samples)

    return AnalyzeResult(
        **_keep(after, want).model_dump(),
        source=source,
        source_file_id=fid,
        chain_applied=chain is not None,
        start_s=round(start / sr, 4),
        duration_s=round(int(audio.shape[1]) / sr, 4),
        sample_rate=sr,
        channels=int(audio.shape[0]),
        format=(
            FormatInfo(
                container=probe.format_name,
                codec=probe.codec_name,
                sample_rate=probe.sample_rate,
                channels=probe.channels,
                bit_depth=probe.bit_depth,
                float_samples=probe.float_samples,
                duration_s=round(float(probe.duration_s), 4),
            )
            if "format" in want
            else None
        ),
        before=_keep(before, want) if before is not None else None,
        change=change,
        warnings=warnings,
    )
