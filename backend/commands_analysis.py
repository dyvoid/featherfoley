"""Analysis commands: what a sound measures, for agents that cannot hear it.

`analyze` measures sounds, or a chain's output without writing a file, with the measurements
in `backend/analysis.py`. It reads only: no file is written and the library is not changed, so a
remote (read-only) client may run it, on library sounds only.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .commands import CommandContext, CommandError, NonBlank, SoundRef, command
from .commands_fx import RegionParams, _decode, _run_chain, _source_path, load_chain

AnalysisField = Literal[
    "format", "levels", "loudness", "silence", "stereo", "spectrum", "onsets", "envelope", "pitch"
]
ALL_FIELDS: tuple[AnalysisField, ...] = (
    "format",
    "levels",
    "loudness",
    "silence",
    "stereo",
    "spectrum",
    "onsets",
    "envelope",
    "pitch",
)

#: Most sounds one `analyze` call measures. They are measured one after another, so this bounds
#: the call's time, not its memory.
MAX_ANALYZE_SOUNDS = 100


class AnalyzeParams(RegionParams):
    sounds: list[SoundRef] = Field(
        min_length=1,
        max_length=MAX_ANALYZE_SOUNDS,
        description=f"Sounds to measure, 1 to {MAX_ANALYZE_SOUNDS}: file_ids, indexed paths or "
        "audio files (a remote client: library sounds only). Each gets its own entry; one that "
        "fails gets an error and the rest are still measured.",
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
        "spectrum, onsets, envelope, pitch. Default: all.",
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


class EnvelopeInfo(BaseModel):
    time_to_peak_s: float | None = Field(
        description="When the level peaks (5 ms RMS), from the start of the part measured."
    )
    attack_s: float | None = Field(
        description="Rise from 10% to 90% of the peak level: a few ms or less for a hit, "
        "longer for a swell. Read every 1 ms; noise-like sounds jitter by a few ms."
    )
    tail_s: float | None = Field(
        description="From the peak until the level falls 30 dB below it and stays there: how "
        "long it rings out."
    )
    tail_cut: bool = Field(
        description="The level is still within 30 dB of the peak at the end: the tail is cut "
        "off or the sound sustains, so tail_s is a minimum."
    )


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
    envelope: EnvelopeInfo | None = None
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


class SoundAnalysis(Measurements):
    """One sound's measurements. When `error` is set, only `source` and `source_file_id` are."""

    source: str
    source_file_id: str | None = Field(description="Set when the sound is in the library.")
    error: str | None = Field(default=None, description="Why this sound could not be measured.")
    chain_applied: bool = Field(
        default=False, description="The measurements are of the chain's output."
    )
    start_s: float | None = Field(
        default=None, description="Start of the part measured, in the sound."
    )
    duration_s: float | None = Field(default=None, description="Length of the part measured.")
    sample_rate: int | None = None
    channels: int | None = Field(default=None, description="Channels of the audio measured.")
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


class AnalyzeResult(BaseModel):
    count: int = Field(description="Sounds measured or failed: one entry each.")
    sounds: list[SoundAnalysis] = Field(description="In the order given.")

    @property
    def warnings(self) -> list[str]:
        """Every sound's warnings, named when there are several: what the CLI prints to stderr.
        Not part of the result (each sound carries its own)."""
        many = len(self.sounds) > 1
        return [
            f"{Path(s.source).name}: {w}" if many else w for s in self.sounds for w in s.warnings
        ]


def _measure(audio: Any, sr: int, want: set[str]) -> Measurements:
    from .analysis import envelope, levels, loudness, onsets, pitch, silence, spectrum, stereo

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
    if "envelope" in want:
        out.envelope = EnvelopeInfo.model_validate(asdict(envelope(audio, sr)))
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
    """Measure sounds, or a chain's output without writing a file: format, peak and true peak,
    RMS, loudness (integrated, short-term, range), silence at the ends, noise floor, stereo
    image, spectrum and bands, onsets, envelope (time to peak, attack, tail) and pitch. Pick
    some with `fields`. With a chain and `compare`, also what the chain changed: try a chain
    this way before writing with fx_render or fx_apply. One entry per sound; a sound that
    fails gets an `error` and the rest are still measured."""
    chain = load_chain(p.chain, files=not ctx.library_only) if p.chain is not None else None
    out: list[SoundAnalysis] = []
    first_error: CommandError | None = None
    for ref in p.sounds:
        source, fid = ref, None
        try:
            source, fid = _source_path(ctx, ref)
            out.append(_analyze_one(ctx, p, chain, source, fid))
        except CommandError as exc:
            first_error = first_error or exc
            out.append(SoundAnalysis(source=source, source_file_id=fid, error=exc.message))
    if first_error is not None and all(s.error is not None for s in out):
        # Nothing measured: fail the call with the first sound's error (and its exit code).
        more = f" (and {len(out) - 1} more failed)" if len(out) > 1 else ""
        raise CommandError(first_error.code, first_error.message + more) from first_error
    return AnalyzeResult(count=len(out), sounds=out)


def _analyze_one(
    ctx: CommandContext, p: AnalyzeParams, chain: Any, source: str, fid: str | None
) -> SoundAnalysis:
    from .analysis import level_warnings
    from .fx.chain import clamp_region
    from .fx.region import resolve_region

    audio, probe = _decode(ctx, source)
    sr = probe.sample_rate
    try:
        span = resolve_region(audio, sr, p.start, p.end, p.trim_silence, p.silence_threshold_db)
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

    return SoundAnalysis(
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


# --- hits ---------------------------------------------------------------------------------------

#: `hits` defaults: hits closer than this (s) are one, and the most listed per sound.
HITS_MIN_GAP_S = 0.05
MAX_HITS = 500


class HitsParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    sounds: list[SoundRef] = Field(
        min_length=1,
        max_length=MAX_ANALYZE_SOUNDS,
        description=f"Sounds to search, 1 to {MAX_ANALYZE_SOUNDS}: file_ids, indexed paths or "
        "audio files (a remote client: library sounds only). One entry each; one that fails "
        "gets an error and the rest are still searched.",
    )
    min_gap_s: float = Field(
        default=HITS_MIN_GAP_S,
        ge=0.005,
        le=10.0,
        description="Hits closer together than this (s) count as one: it starts at the first and "
        "peaks at the loudest.",
    )
    max_hits: int | None = Field(
        default=None,
        ge=1,
        le=MAX_HITS,
        description="Only the loudest this many, still in time order. Default: all "
        f"(at most {MAX_HITS}).",
    )
    start: Literal["first", "peak"] = Field(
        default="first",
        description="Where a hit starts: 'first', its first sound (a crack-up or build-up "
        "included); 'peak', the onset of its loudest transient, for tight one-shots (earlier "
        "cracks are then in no hit, and attack_s is shorter).",
    )


class HitInfo(BaseModel):
    start_s: float = Field(
        description="Where to cut in: the zero crossing just before the attack (per `start`), "
        "in the sound."
    )
    peak_s: float = Field(description="The hit's loudest sample.")
    end_s: float = Field(
        description="Where to cut out: where the level stays 30 dB under the hit's peak (on a "
        "zero crossing), or the next hit's start_s."
    )
    peak_dbfs: float = Field(description="The hit's loudest sample, in dBFS.")
    attack_s: float = Field(
        description="Rise from 10% to 90% of its peak level (5 ms RMS), from start_s on."
    )
    tail_s: float = Field(description="From its peak level to end_s.")
    tail_cut: bool = Field(
        description="The next hit (or the end of the sound) comes before this one has died "
        "away: cut at end_s and its tail is shortened."
    )


class SoundHits(BaseModel):
    source: str
    source_file_id: str | None = Field(description="Set when the sound is in the library.")
    error: str | None = Field(default=None, description="Why this sound could not be searched.")
    duration_s: float | None = Field(default=None, description="The sound's length.")
    count: int = Field(default=0, description="Hits found, also those max_hits leaves out.")
    hits: list[HitInfo] = Field(default_factory=list, description="In time order.")


class HitsResult(BaseModel):
    count: int = Field(description="Sounds searched or failed: one entry each.")
    sounds: list[SoundHits] = Field(description="In the order given.")


@command("hits", HitsParams, HitsResult)
def hits(ctx: CommandContext, p: HitsParams) -> HitsResult:
    """Find each hit in sounds (steps, knocks, impacts in one take): where to cut it in and out
    on zero crossings, its peak and its envelope. Nothing is written: cut one out with
    fx_render's start and end."""
    from .hits import find_hits

    out: list[SoundHits] = []
    first_error: CommandError | None = None
    for ref in p.sounds:
        source, fid = ref, None
        try:
            source, fid = _source_path(ctx, ref)
            audio, probe = _decode(ctx, source)
            sr = probe.sample_rate
            found = find_hits(audio, sr, p.min_gap_s, p.max_hits or MAX_HITS, p.start)
            out.append(
                SoundHits(
                    source=source,
                    source_file_id=fid,
                    duration_s=round(int(audio.shape[1]) / sr, 4),
                    count=found.count,
                    hits=[HitInfo.model_validate(asdict(h)) for h in found.hits],
                )
            )
        except CommandError as exc:
            first_error = first_error or exc
            out.append(SoundHits(source=source, source_file_id=fid, error=exc.message))
    if first_error is not None and all(s.error is not None for s in out):
        more = f" (and {len(out) - 1} more failed)" if len(out) > 1 else ""
        raise CommandError(first_error.code, first_error.message + more) from first_error
    return HitsResult(count=len(out), sounds=out)


# --- text_match ---------------------------------------------------------------------------------

#: Most sounds and descriptions one `text_match` call scores.
MAX_MATCH_SOUNDS = 50
MAX_MATCH_DESCRIPTIONS = 20
#: The audio-text model listens at this rate, in mono.
MODEL_RATE = 48000


class TextMatchParams(RegionParams):
    sounds: list[SoundRef] = Field(
        min_length=1,
        max_length=MAX_MATCH_SOUNDS,
        description=f"Sounds to score, 1 to {MAX_MATCH_SOUNDS}: file_ids, indexed paths or audio "
        "files (a remote client: library sounds only).",
    )
    descriptions: list[NonBlank] = Field(
        min_length=1,
        max_length=MAX_MATCH_DESCRIPTIONS,
        description="What the sound should be, in words, as in a search "
        f'("heavy wooden door slam"); 1 to {MAX_MATCH_DESCRIPTIONS}.',
    )
    chain: str | dict[str, Any] | None = Field(
        default=None,
        description="A chain file's path, or the chain itself: score its output instead, "
        "without writing a file (does the processed sound still match?).",
    )


class DescriptionScore(BaseModel):
    description: str
    score: float = Field(
        description="Audio-text similarity of the best-matching part, as search's clap_score."
    )
    whole_score: float = Field(description="Similarity of the sound as a whole.")
    match_level: int = Field(description="0 (very weak) to 4 (strong), graded like search results.")
    close_match: bool = Field(description="Strong enough to count as a close match (level 2+).")
    best_start_s: float = Field(description="Start of the best-matching part, in the sound.")
    best_end_s: float


class SoundMatch(BaseModel):
    source: str
    source_file_id: str | None
    best_description: str | None = Field(description="The description that fits best.")
    scores: list[DescriptionScore] = Field(description="One per description, in the order given.")
    error: str | None = Field(default=None, description="Why this sound could not be scored.")


class TextMatchResult(BaseModel):
    count: int
    sounds: list[SoundMatch] = Field(
        description="In the order given; sort by a description's score to rank them."
    )


def _stored_windows(
    ctx: CommandContext, fid: str | None
) -> tuple[Any, list[float], list[float]] | None:
    """The indexed analysis windows of a library sound, when the index holds this model's."""
    import numpy as np

    if fid is None:
        return None
    stored_model, _ = ctx.store.get_stored_model_info()
    if stored_model != ctx.config.embedding.model_id:
        return None
    rows = ctx.store.get_chunks_for_file(fid, include_vec=True)
    if not rows:
        return None
    vecs = np.asarray([r["vec"] for r in rows], dtype=np.float32)
    return vecs, [float(r["start_s"]) for r in rows], [float(r["end_s"]) for r in rows]


def _embedded_windows(
    ctx: CommandContext, model: Any, p: TextMatchParams, chain: Any, source: str
) -> tuple[Any, list[float], list[float], float]:
    """The sound (or the chain's output, or a part) embedded as the index would: mono at the
    model's rate, cut into its windows. Window times are in the sound, from `start_s`."""
    from scipy import signal

    from .fx.chain import clamp_region
    from .fx.region import resolve_region

    audio, probe = _decode(ctx, source)
    sr = probe.sample_rate
    try:
        span = resolve_region(audio, sr, p.start, p.end, p.trim_silence, p.silence_threshold_db)
    except ValueError as exc:
        raise CommandError("invalid_argument", f"{Path(source).name}: {exc}") from exc
    start, end = clamp_region(span, int(audio.shape[1]))
    if chain is not None:
        region_chain = chain.model_copy(update={"region": span})
        audio = _run_chain(ctx, region_chain, audio, sr, Path(source).name)
    else:
        audio = audio[:, start:end]
    mono = audio.mean(axis=0)
    if sr != MODEL_RATE:
        mono = signal.resample_poly(mono, MODEL_RATE, sr)
    emb = model.embed_audio(mono.astype("float32"), sample_rate=MODEL_RATE)
    offset = start / sr
    return emb.chunk_vecs, list(emb.start_times), list(emb.end_times), offset


@command("text_match", TextMatchParams, TextMatchResult, server=True, uses_model=True)
def text_match(ctx: CommandContext, p: TextMatchParams) -> TextMatchResult:
    """Score sounds against descriptions with the audio-text model search uses: does a sound,
    a part of it or a chain's output still sound like "a heavy door slam"? Also ranks
    candidates for one description. Nothing is written."""
    import numpy as np

    from .embed_common import compute_mean_file_vec, l2_normalize
    from .search import CLOSE_MATCH_LEVEL, match_level

    chain = load_chain(p.chain, files=not ctx.library_only) if p.chain is not None else None
    # Every sound is resolved first, so an unknown one fails before the model loads.
    sources = [_source_path(ctx, ref) for ref in p.sounds]
    whole_sound = chain is None and p.start is None and p.end is None and not p.trim_silence
    steps = ctx.config.search.text_match_steps
    out: list[SoundMatch] = []
    with ctx.engine.model.lazy(ctx.store) as model:
        texts = l2_normalize(model.embed_texts(list(p.descriptions)))
        for source, fid in sources:
            try:
                stored = _stored_windows(ctx, fid) if whole_sound else None
                if stored is not None:
                    vecs, starts, ends = stored
                    offset = 0.0
                else:
                    vecs, starts, ends, offset = _embedded_windows(ctx, model, p, chain, source)
            except CommandError as exc:
                out.append(
                    SoundMatch(
                        source=source,
                        source_file_id=fid,
                        best_description=None,
                        scores=[],
                        error=exc.message,
                    )
                )
                continue
            vecs = l2_normalize(np.asarray(vecs, dtype=np.float32))
            sims = vecs @ texts.T  # windows x descriptions
            whole = compute_mean_file_vec(vecs) @ texts.T
            scores: list[DescriptionScore] = []
            for j, text in enumerate(p.descriptions):
                best = int(np.argmax(sims[:, j]))
                score = float(sims[best, j])
                level = match_level(score, steps)
                scores.append(
                    DescriptionScore(
                        description=text,
                        score=round(score, 4),
                        whole_score=round(float(whole[j]), 4),
                        match_level=level,
                        close_match=level >= CLOSE_MATCH_LEVEL,
                        best_start_s=round(offset + starts[best], 3),
                        best_end_s=round(offset + ends[best], 3),
                    )
                )
            top = max(scores, key=lambda s: s.score)
            out.append(
                SoundMatch(
                    source=source,
                    source_file_id=fid,
                    best_description=top.description,
                    scores=scores,
                )
            )
    if all(s.error is not None for s in out):
        raise CommandError("failed", f"No sound could be scored: {out[0].error}")
    return TextMatchResult(count=len(out), sounds=out)


# --- picture ------------------------------------------------------------------------------------


class PictureParams(RegionParams):
    sound: SoundRef = Field(
        min_length=1,
        description="A file_id, an indexed path or any audio file (a remote client: library "
        "sounds only).",
    )
    chain: str | dict[str, Any] | None = Field(
        default=None,
        description="A chain file's path, or the chain itself: draw its output instead, "
        "without writing an audio file.",
    )
    view: Literal["both", "waveform", "spectrogram"] = Field(
        default="both",
        description="both: the waveform per channel above a spectrogram; or one of them.",
    )
    width: int = Field(default=1200, ge=200, le=4000, description="Pixels, 200 to 4000.")
    height: int = Field(default=600, ge=100, le=2000, description="Pixels, 100 to 2000.")


class PictureInfo(BaseModel):
    """What a picture shows; `PictureResult` adds the image itself."""

    source: str
    source_file_id: str | None = Field(description="Set when the sound is in the library.")
    chain_applied: bool = Field(description="The picture is of the chain's output.")
    start_s: float = Field(description="Start of the part drawn, in the sound.")
    duration_s: float = Field(description="Length of the part drawn.")
    sample_rate: int
    channels: int
    view: str
    width: int
    height: int


class PictureResult(PictureInfo):
    png_base64: str = Field(
        description="The PNG: waveform lanes (peak range light, RMS darker, red marks at full "
        "scale) above a spectrogram (log frequency, 20 Hz at the bottom, loudest brightest, "
        "90 dB range); time marks below in seconds of the sound."
    )


@command("picture", PictureParams, PictureResult)
def picture(ctx: CommandContext, p: PictureParams) -> PictureResult:
    """Draw a sound, a part of it or a chain's output as a PNG image: the waveform of each
    channel above a spectrogram, with time and frequency marks. For agents that read images;
    nothing is written."""
    import base64

    from .fx.chain import clamp_region
    from .fx.region import resolve_region
    from .picture import render_png

    chain = load_chain(p.chain, files=not ctx.library_only) if p.chain is not None else None
    source, fid = _source_path(ctx, p.sound)
    audio, probe = _decode(ctx, source)
    sr = probe.sample_rate
    try:
        span = resolve_region(audio, sr, p.start, p.end, p.trim_silence, p.silence_threshold_db)
    except ValueError as exc:
        raise CommandError("invalid_argument", f"{Path(source).name}: {exc}") from exc
    start, end = clamp_region(span, int(audio.shape[1]))
    if chain is not None:
        region_chain = chain.model_copy(update={"region": span})
        audio = _run_chain(ctx, region_chain, audio, sr, Path(source).name)
    else:
        audio = audio[:, start:end]
    png = render_png(audio, sr, p.width, p.height, p.view, start_s=start / sr)
    return PictureResult(
        source=source,
        source_file_id=fid,
        chain_applied=chain is not None,
        start_s=round(start / sr, 4),
        duration_s=round(int(audio.shape[1]) / sr, 4),
        sample_rate=sr,
        channels=int(audio.shape[0]),
        view=p.view,
        width=p.width,
        height=p.height,
        png_base64=base64.b64encode(png).decode("ascii"),
    )
