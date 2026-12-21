"""Effects modules built on ffmpeg's audio filters (ADR 0016).

Each module is a parameter model in audio-engineering terms (dB, ms, ratios) and a function
that turns those numbers into a filter graph for `ffmpeg_filter.run_filter`. The filters'
own option names and units stay in here: nothing the user sees (labels, units, tooltips,
descriptions, error messages) names the filter or follows its naming. None of these modules
changes the sound's length.
"""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from pydantic import ConfigDict, Field

from . import dsp, traces
from .ffmpeg_filter import run_filter
from .moduledef import MixParams, ModuleDef, Preset, Processed
from .moduledef import num_field as _num


def _opt(value: float, lo: float, hi: float) -> str:
    """A filter option value: clamped to the filter's own range, locale-free."""
    if not math.isfinite(value):
        raise ValueError(f"Non-finite filter option: {value!r}")
    return f"{min(max(value, lo), hi):.9g}"


# ----- Compressor -----

COMP_MAX_MAKEUP_DB = 36.0
#: Share of the static gain reduction at 0 dBFS that Auto makeup gives back. 1.0 would bring a
#: full-scale steady sound back to full scale, which pushes transients far past it while the
#: attack is still closing; half still lets transient peaks rise a few dB (see ADR 0016).
AUTO_MAKEUP_SHARE = 0.5


class CompressorParams(MixParams):
    threshold_db: float = _num(
        -18.0,
        -60.0,
        0.0,
        "Threshold",
        "dB",
        step=0.5,
        tip="The level above which the sound is turned down. Lower values compress more of the"
        " sound.",
    )
    ratio: float = _num(
        4.0,
        1.0,
        20.0,
        "Ratio",
        ":1",
        "log",
        step=0.1,
        tip="How strongly levels above the threshold are reduced: at 4:1, a level 8 dB over the"
        " threshold comes out 2 dB over it. 1:1 does nothing; 20:1 is close to limiting.",
    )
    attack_ms: float = _num(
        10.0,
        0.1,
        300.0,
        "Attack",
        "ms",
        "log",
        step=0.1,
        tip="How quickly the gain comes down once the level goes over the threshold. Short"
        " attacks catch transients; longer ones let the start of each hit through.",
    )
    release_ms: float = _num(
        100.0,
        5.0,
        3000.0,
        "Release",
        "ms",
        "log",
        step=1,
        tip="How quickly the gain recovers once the level drops back under the threshold. Short"
        " releases can pump on sustained sound; long ones smooth it out.",
    )
    knee_db: float = _num(
        6.0,
        0.0,
        18.0,
        "Knee",
        "dB",
        step=0.5,
        tip="How gradually compression sets in around the threshold: 0 dB starts it abruptly at"
        " the threshold, wider knees ease into it over this many dB.",
    )
    makeup_db: float = _num(
        0.0,
        0.0,
        COMP_MAX_MAKEUP_DB,
        "Makeup",
        "dB",
        step=0.5,
        tip="Raises the compressed sound by this much to win back the level the compression"
        " took away.",
        shown_when={"auto_makeup": False},
    )
    auto_makeup: bool = Field(
        default=True,
        title="Auto makeup",
        description="Raises the compressed sound by an amount worked out from the threshold,"
        " ratio and knee, so it stays about as loud as before. Turn it off to set Makeup by"
        " hand.",
    )
    detection: Literal["rms", "peak"] = Field(
        default="rms",
        title="Detection",
        description="How the level is measured. RMS follows the average loudness for smooth,"
        " even compression; Peak reacts to every peak for tighter control.",
        json_schema_extra={"labels": {"rms": "RMS", "peak": "Peak"}},
    )


def static_gain_db(level_db: float, threshold_db: float, ratio: float, knee_db: float) -> float:
    """The compressor's steady-state gain (<= 0) for a level, soft knee centred on the
    threshold (the standard quadratic knee)."""
    over = level_db - threshold_db
    slope = 1.0 / ratio - 1.0
    if knee_db > 0 and abs(over) <= knee_db / 2:
        return slope * (over + knee_db / 2) ** 2 / (2 * knee_db)
    return slope * over if over > 0 else 0.0


def auto_makeup_db(p: CompressorParams) -> float:
    """Auto makeup: a share of the gain reduction a full-scale (0 dBFS) level would get."""
    reduction = -static_gain_db(0.0, p.threshold_db, p.ratio, p.knee_db)
    return min(reduction * AUTO_MAKEUP_SHARE, COMP_MAX_MAKEUP_DB)


def compressor_graph(p: CompressorParams) -> str:
    makeup_db = _compressor_makeup_db(p)
    # The filter's knee is the ratio between the knee's ends, centred on the threshold.
    opts = {
        "threshold": _opt(dsp.db_to_factor(p.threshold_db), 0.000976563, 1.0),
        "ratio": _opt(p.ratio, 1.0, 20.0),
        "attack": _opt(p.attack_ms, 0.01, 2000.0),
        "release": _opt(p.release_ms, 0.01, 9000.0),
        "makeup": _opt(dsp.db_to_factor(makeup_db), 1.0, 64.0),
        "knee": _opt(dsp.db_to_factor(p.knee_db), 1.0, 8.0),
        "detection": p.detection,
    }
    return "acompressor=" + ":".join(f"{k}={v}" for k, v in opts.items())


def _compressor_makeup_db(p: CompressorParams) -> float:
    return auto_makeup_db(p) if p.auto_makeup else p.makeup_db


def _compressor(x: dsp.Audio, sr: int, p: CompressorParams) -> Processed:
    makeup_db = _compressor_makeup_db(p)
    return Processed(
        run_filter(x, sr, compressor_graph(p)), {"makeup_db": makeup_db}, delta_gain_db=makeup_db
    )


def compressor_trace(x: dsp.Audio, y: dsp.Audio, sr: int, p: CompressorParams) -> traces.Trace:
    """What the compressor took off per hop, before makeup (a fixed gain): the measured output /
    input over makeup. `y` is the compressor's own output, before the Mix (chain.module_trace).
    The level is the detector's kind (RMS or peak) of the channel-averaged input."""
    hop = traces.trace_hop(sr)
    total = traces.gain_per_hop(np.asarray(y, np.float64), np.asarray(x, np.float64), hop)
    makeup = dsp.db_to_factor(_compressor_makeup_db(p))
    # Only measured hops are divided; the rest then keep the previous hop's gain.
    mixed = traces.hold(total / makeup)
    a = traces.averaged_abs(x)
    if p.detection == "rms":
        level = traces.rms_level_db(a, hop, sr)
    else:
        level = traces.peak_level_db(a, hop)
    return traces.finish(hop, level, np.maximum(mixed, 0.0))


# ----- De-esser -----

#: The de-esser runs as if the sound were at this rate, whatever its real rate (the samples are
#: relabelled, not resampled, so nothing changes but the filter's arithmetic). At other rates
#: the filter's frequency control reaches only part of the range (at 96 kHz about 4.7 kHz at
#: most), and below 44.1 kHz it scales the wrong way; relabelled, one table serves every rate.
DEESS_REF_RATE = 44100
#: The crossover (Hz, -3 dB) of the filter's split at DEESS_REF_RATE for its frequency option
#: (0..1), measured with noise through the split at full de-essing (ADR 0018). For a crossover
#: of X Hz at rate sr, look up X * DEESS_REF_RATE / sr. Monotonic up to the last row;
#: above it the split stops behaving like a crossover.
DEESS_FREQ_TABLE: tuple[tuple[float, float], ...] = (
    (0.20, 141.0),
    (0.24, 206.0),
    (0.28, 283.0),
    (0.32, 370.0),
    (0.36, 475.0),
    (0.40, 603.0),
    (0.44, 746.0),
    (0.48, 904.0),
    (0.52, 1091.0),
    (0.56, 1296.0),
    (0.60, 1533.0),
    (0.64, 1836.0),
    (0.68, 2175.0),
    (0.72, 2591.0),
    (0.76, 3097.0),
    (0.80, 3752.0),
    (0.84, 4682.0),
    (0.88, 6183.0),
    (0.90, 7296.0),
    (0.91, 8393.0),
)
#: How far Intensity's 0..100% moves the filter's detector sensitivity (dB). The filter's own
#: scale is 0..78 dB; this span ends at its top for 96 kHz sound (see DEESS_RATE_COMP_DB), so
#: above 96 kHz the top of the control reaches the filter's limit early and does no more.
DEESS_INTENSITY_SPAN_DB = 58.0
#: The detector reads sample-to-sample differences, which shrink as the rate rises: at 96 kHz
#: the same sound needs about 20 dB more sensitivity than at 44.1 kHz. This many dB per decade
#: of rate above DEESS_REF_RATE keeps a given Intensity about as strong at every rate.
DEESS_RATE_COMP_DB = 60.0
#: The filter's sensitivity scale at full intensity (its own constant).
_DEESS_SENSE_MAX = 8192.0
#: The filter's most reduction (dB) at its max-reduction option 0; 1 is none.
_DEESS_MAX_REDUCTION_DB = 48.0


class DeEsserParams(MixParams):
    # The schema's title is shown with the registry; the class name, lower-cased, contains the
    # filter's name.
    model_config = ConfigDict(extra="forbid", frozen=True, title="De-esser", allow_inf_nan=False)

    intensity_pct: float = _num(
        50.0,
        0.0,
        100.0,
        "Intensity",
        "%",
        step=1,
        tip="How readily harsh high frequencies are turned down. Raise it until the sharp"
        " sounds are tamed; 0% does nothing.",
    )
    max_reduction_db: float = _num(
        12.0,
        0.0,
        _DEESS_MAX_REDUCTION_DB,
        "Max reduction",
        "dB",
        step=0.5,
        tip="The most the high frequencies can be turned down. Lower values keep more of the"
        " sharpness on the loudest moments.",
    )
    frequency_hz: float = _num(
        3000.0,
        500.0,
        8000.0,
        "Frequency",
        "Hz",
        "log",
        step=10,
        tip="Where the reduced range starts: sound above this frequency is turned down, sound"
        " below it is left alone. At low sample rates the highest settings are out of reach and"
        " the highest one possible is used.",
    )


def deess_frequency_option(frequency_hz: float, sample_rate: int) -> tuple[float, float]:
    """The filter's frequency option for a crossover at `frequency_hz`, and the crossover (Hz)
    it gives at `sample_rate` (lower when the rate cannot reach the one asked for)."""
    if not math.isfinite(frequency_hz) or sample_rate <= 0:
        raise ValueError("frequency_hz must be finite and sample_rate must be positive")
    ref_hz = frequency_hz * DEESS_REF_RATE / sample_rate
    table = DEESS_FREQ_TABLE
    if ref_hz <= table[0][1]:
        f, got = table[0]
    elif ref_hz >= table[-1][1]:
        f, got = table[-1]
    else:
        f, got = table[-1]
        for (f0, h0), (f1, h1) in zip(table, table[1:], strict=False):
            if h0 <= ref_hz <= h1:
                t = (math.log(ref_hz) - math.log(h0)) / (math.log(h1) - math.log(h0))
                f, got = f0 + t * (f1 - f0), ref_hz
                break
    return f, got * sample_rate / DEESS_REF_RATE


def deess_intensity_option(intensity_pct: float, sample_rate: int) -> float:
    """The filter's intensity option (0..1) for Intensity (%) at `sample_rate`."""
    if intensity_pct <= 0:
        return 0.0
    sense_db = intensity_pct / 100 * DEESS_INTENSITY_SPAN_DB + DEESS_RATE_COMP_DB * math.log10(
        sample_rate / DEESS_REF_RATE
    )
    # The filter's sensitivity is option**5 * _DEESS_SENSE_MAX.
    return min(1.0, max(0.0, (10 ** (sense_db / 20) / _DEESS_SENSE_MAX) ** 0.2))


def deesser_graph(p: DeEsserParams, sample_rate: int) -> str:
    f, _ = deess_frequency_option(p.frequency_hz, sample_rate)
    opts = {
        "i": _opt(deess_intensity_option(p.intensity_pct, sample_rate), 0.0, 1.0),
        "m": _opt(1.0 - p.max_reduction_db / _DEESS_MAX_REDUCTION_DB, 0.0, 1.0),
        "f": _opt(f, 0.0, 1.0),
        "s": "o",
    }
    graph = "deesser=" + ":".join(f"{k}={v}" for k, v in opts.items())
    if sample_rate == DEESS_REF_RATE:
        return graph
    return f"asetrate={DEESS_REF_RATE},{graph},asetrate={sample_rate}"


def _deesser_headroom(x: dsp.Audio) -> float:
    """Power-of-two scale >= 1 keeping |x / headroom| < 1 so the de-esser's (1 - |x|) split stays
    stable on hot chains (> 0 dBFS) without introducing float32 mantissa rounding. Leaves <= 0 dBFS
    signals bit-for-bit untouched."""
    peak = dsp.peak_of(x)
    if peak <= 1.0:
        return 1.0
    return float(2.0 ** (math.floor(math.log2(peak)) + 1))


def _deesser(x: dsp.Audio, sr: int, p: DeEsserParams) -> Processed:
    _, applied = deess_frequency_option(p.frequency_hz, sr)
    headroom = _deesser_headroom(x)
    if headroom > 1.0:
        x_in = (x / np.float32(headroom)).astype(np.float32, copy=False)
        out = (run_filter(x_in, sr, deesser_graph(p, sr)) * np.float32(headroom)).astype(
            np.float32, copy=False
        )
    else:
        out = run_filter(x, sr, deesser_graph(p, sr))
    return Processed(out, {"frequency_hz": applied})


def deesser_split_low(x: dsp.Audio, amount: float) -> np.ndarray:
    """The low part of the filter's split, per channel: a one-pole low-pass whose coefficient
    is `amount` scaled by (1 - |x|), run as two interleaved states (one on the even samples, one
    on the odd). It depends on the input only, not on what the filter turns down, so it is
    recomputed here exactly; the reduction itself is then measured (deesser_trace)."""
    x64 = np.asarray(x, dtype=np.float64)
    low = np.empty_like(x64)
    for c in range(x64.shape[0]):
        for phase in (0, 1):
            xs = x64[c, phase::2]
            # Above full scale k turns negative and the pole passes 1, as in the filter.
            k = (1.0 - np.abs(xs)) * amount
            low[c, phase::2] = traces.time_varying_one_pole(xs, 1.0 - k, k)
    return low


def deesser_trace(x: dsp.Audio, y: dsp.Audio, sr: int, p: DeEsserParams) -> traces.Trace:
    """How far the band above the split was turned down per hop, and that band's peak level.

    The filter sends out low + high / ratio, where high = input - low. With the split's low
    part recomputed from the input, the measured output gives high / ratio, so the ratio per
    hop is the level of the input's highs against the output's. The level is the highs' peak
    over the channels."""
    hop = traces.trace_hop(sr)
    option, _ = deess_frequency_option(p.frequency_hz, sr)
    headroom = _deesser_headroom(x)
    x64 = np.asarray(x, dtype=np.float64)
    y64 = np.asarray(y, dtype=np.float64)
    if headroom > 1.0:
        low = deesser_split_low((x / np.float32(headroom)).astype(np.float32), option**2) * headroom
    else:
        low = deesser_split_low(x, option**2)
    highs = x64 - low
    kept = y64 - low
    # kept = highs / ratio sample by sample.
    gain = traces.hold(traces.gain_per_hop(kept, highs, hop))
    level = traces.peak_level_db(np.abs(highs).max(axis=0), hop)
    return traces.finish(hop, level, gain)


# ----- Gate -----

GATE_MAX_RANGE_DB = 80.0


class GateParams(MixParams):
    threshold_db: float = _num(
        -40.0,
        -80.0,
        0.0,
        "Threshold",
        "dB",
        step=0.5,
        tip="The level below which the sound is turned down. Raise it to cut more of the quiet"
        " parts.",
    )
    ratio: float = _num(
        10.0,
        1.0,
        20.0,
        "Ratio",
        ":1",
        "log",
        step=0.1,
        tip="How steeply levels below the threshold are turned down: at 2:1, a level 5 dB under"
        " the threshold comes out 10 dB under it. Low ratios soften quiet parts (expansion),"
        " high ratios shut them off (gating). 1:1 does nothing.",
    )
    range_db: float = _num(
        40.0,
        0.0,
        GATE_MAX_RANGE_DB,
        "Range",
        "dB",
        step=0.5,
        tip="The most the sound is turned down while the gate is closed. Small values only"
        " lower the quiet parts; large values silence them.",
    )
    attack_ms: float = _num(
        1.0,
        0.1,
        300.0,
        "Attack",
        "ms",
        "log",
        step=0.1,
        tip="How quickly the gate opens once the level rises over the threshold. Short attacks"
        " keep the start of each hit; longer ones fade it in.",
    )
    release_ms: float = _num(
        100.0,
        5.0,
        3000.0,
        "Release",
        "ms",
        "log",
        step=1,
        tip="How quickly the gate closes once the level falls under the threshold. Short"
        " releases cut tails off; long ones let them ring out.",
    )
    knee_db: float = _num(
        6.0,
        0.0,
        18.0,
        "Knee",
        "dB",
        step=0.5,
        tip="How gradually the gate closes around the threshold: 0 dB switches abruptly at the"
        " threshold, wider knees ease in over this many dB.",
    )


def gate_static_gain_db(
    level_db: float, threshold_db: float, ratio: float, knee_db: float, range_db: float
) -> float:
    """The gate's steady-state gain (dB, <= 0) for a level: downward expansion under the
    threshold, eased over the knee (a cubic Hermite in the log domain, as the filter does),
    never below -range_db."""
    lo, hi = threshold_db - knee_db / 2, threshold_db + knee_db / 2
    if level_db >= hi:
        return 0.0
    if knee_db > 0 and level_db > lo:
        t = (level_db - lo) / (hi - lo)
        p0, p1 = (lo - threshold_db) * ratio + threshold_db, hi
        m0, m1 = ratio * (hi - lo), 1.0 * (hi - lo)
        out = (
            (2 * p0 + m0 - 2 * p1 + m1) * t**3
            + (-3 * p0 - 2 * m0 + 3 * p1 - m1) * t**2
            + m0 * t
            + p0
        )
        gain = out - level_db
    else:
        gain = (ratio - 1) * (level_db - threshold_db)
    return max(-range_db, min(0.0, gain))


def gate_graph(p: GateParams) -> str:
    # Peak detection: the gate opens on the level of every peak, and its ratio and knee then
    # mean what they say in dB (in the filter's RMS mode both act on the squared level).
    opts = {
        "threshold": _opt(dsp.db_to_factor(p.threshold_db), 0.0, 1.0),
        "ratio": _opt(p.ratio, 1.0, 9000.0),
        "range": _opt(dsp.db_to_factor(-p.range_db), 0.0, 1.0),
        "attack": _opt(p.attack_ms, 0.01, 9000.0),
        "release": _opt(p.release_ms, 0.01, 9000.0),
        "knee": _opt(dsp.db_to_factor(p.knee_db), 1.0, 8.0),
        "detection": "peak",
        "link": "average",
        "mode": "downward",
    }
    return "agate=" + ":".join(f"{k}={v}" for k, v in opts.items())


def _gate(x: dsp.Audio, sr: int, p: GateParams) -> Processed:
    return Processed(run_filter(x, sr, gate_graph(p)))


def gate_trace(x: dsp.Audio, y: dsp.Audio, sr: int, p: GateParams) -> traces.Trace:
    """What the gate took off per hop (the measured output / input) and the peak level of the
    channel-averaged input, which its peak detector reads."""
    hop = traces.trace_hop(sr)
    gain = traces.hold(
        traces.gain_per_hop(np.asarray(y, np.float64), np.asarray(x, np.float64), hop)
    )
    return traces.finish(hop, traces.peak_level_db(traces.averaged_abs(x), hop), gain)


# ----- Limiter -----

LIMIT_MAX_DRIVE_DB = 24.0
LIMIT_MIN_CEILING_DB = -24.0


class LimiterParams(MixParams):
    drive_db: float = _num(
        0.0,
        0.0,
        LIMIT_MAX_DRIVE_DB,
        "Drive",
        "dB",
        step=0.5,
        tip="Raises the sound by this much before it is limited, so more of it is held at the"
        " ceiling and it gets louder overall. 0 dB only catches the peaks above the ceiling.",
    )
    ceiling_db: float = _num(
        -1.0,
        LIMIT_MIN_CEILING_DB,
        0.0,
        "Ceiling",
        "dB",
        step=0.1,
        tip="The highest peak level that comes out. Peaks that would pass it are turned down"
        " to it.",
    )
    attack_ms: float = _num(
        5.0,
        0.1,
        80.0,
        "Attack",
        "ms",
        "log",
        step=0.1,
        tip="How far ahead the limiter looks for a peak, and how long it takes to turn the"
        " sound down before it. Short attacks keep transients sharp but can distort; longer"
        " ones are smoother.",
    )
    release_ms: float = _num(
        50.0,
        1.0,
        8000.0,
        "Release",
        "ms",
        "log",
        step=1,
        tip="How quickly the gain recovers after a peak. Short releases keep the sound loud but"
        " can distort or pump; long ones are smoother but hold the level down longer.",
    )


def limiter_static_gain_db(level_db: float, drive_db: float, ceiling_db: float) -> float:
    """The limiter's steady-state gain (dB, <= 0) for a level after the drive: none up to the
    ceiling, then whatever brings it down to the ceiling."""
    return min(0.0, ceiling_db - (level_db + drive_db))


def limiter_graph(p: LimiterParams, sample_rate: int) -> str:
    # Auto level would re-normalize the output after limiting, and latency compensation keeps
    # the output on the input's samples (the lookahead otherwise delays it by the attack). The
    # filter refuses a lookahead shorter than one sample, which the shortest attack is at low
    # rates, so it gets at least one.
    min_attack_ms = 1000.0 / sample_rate * 1.001
    opts = {
        "level_in": _opt(dsp.db_to_factor(p.drive_db), 0.015625, 64.0),
        "limit": _opt(dsp.db_to_factor(p.ceiling_db), 0.0625, 1.0),
        "attack": _opt(max(p.attack_ms, min_attack_ms), 0.1, 80.0),
        "release": _opt(p.release_ms, 1.0, 8000.0),
        "level": "0",
        "latency": "1",
    }
    return "alimiter=" + ":".join(f"{k}={v}" for k, v in opts.items())


def _limiter(x: dsp.Audio, sr: int, p: LimiterParams) -> Processed:
    # The ceiling is where the gain reduction starts, not a gain; the drive is the only gain.
    return Processed(run_filter(x, sr, limiter_graph(p, sr)), delta_gain_db=p.drive_db)


def limiter_trace(x: dsp.Audio, y: dsp.Audio, sr: int, p: LimiterParams) -> traces.Trace:
    """What the limiter took off per hop, apart from its drive (a fixed gain): the measured
    output / input over the drive. The level is the input's peak over the channels, which its
    detector reads (before the drive, so it sits on the card's transfer curve)."""
    hop = traces.trace_hop(sr)
    x64 = np.asarray(x, np.float64)
    gain = traces.gain_per_hop(np.asarray(y, np.float64), x64, hop)
    total = traces.hold(gain / dsp.db_to_factor(p.drive_db))
    level = traces.peak_level_db(np.abs(x64).max(axis=0), hop)
    return traces.finish(hop, level, total)


# ----- De-noise -----

DENOISE_MAX_REDUCTION_DB = 40.0
#: The filter's own noise-floor range (dB).
DENOISE_FLOOR_RANGE = (-80.0, -20.0)
#: The measured floor is the level of the sound's quietest blocks: this long (ms) each ...
DENOISE_BLOCK_MS = 50.0
#: ... at this percentile of the blocks' levels (the quiet stretches between the sound).
DENOISE_FLOOR_PERCENTILE = 10.0
#: The auto floor sits this far (dB) above the measured noise level: the filter treats the
#: floor as the top of the noise, so at the level itself it removes only part of the reduction.
#: Raise it to remove more of a noise that wanders; lower it if quiet detail goes with it.
DENOISE_AUTO_MARGIN_DB = 6.0
#: The filter fades its output in over its first ~35 ms while it learns the noise. The sound is
#: run with this much (ms) of its own start mirrored in front, and that lead-in is dropped, so
#: the sound's real start comes out whole.
DENOISE_LEAD_IN_MS = 100.0


def denoise_latency_frames(sample_rate: int) -> int:
    """How late the filter's output comes: two hops of its 25 ms analysis window (pinned
    against the filter itself in tests/test_fx_denoise.py)."""
    return 2 * (int(sample_rate * 0.025) // 2)


class DenoiseParams(MixParams):
    reduction_db: float = _num(
        12.0,
        1.0,
        DENOISE_MAX_REDUCTION_DB,
        "Reduction",
        "dB",
        step=0.5,
        tip="How far the noise is turned down. More removes more of it, and past about"
        " 20 dB what remains can start to sound watery.",
    )
    auto_floor: bool = Field(
        default=True,
        title="Auto floor",
        description="Measures the noise in the sound's quietest stretches and sets Floor from"
        " it. Turn it off to set Floor by hand, for a sound with no quiet stretch to measure.",
    )
    floor_db: float = _num(
        -50.0,
        DENOISE_FLOOR_RANGE[0],
        DENOISE_FLOOR_RANGE[1],
        "Floor",
        "dB",
        step=0.5,
        tip="The level of the noise to remove: everything around it and below is treated as"
        " noise. Set it just above the hiss you hear in the quiet parts.",
    )


def noise_floor_db(x: dsp.Audio, sample_rate: int) -> float:
    """The level (dBFS RMS) of the sound's quietest stretches: the noise between its events."""
    block = max(1, int(sample_rate * DENOISE_BLOCK_MS / 1000.0))
    frames = x.shape[1]
    if frames == 0:
        return DENOISE_FLOOR_RANGE[0]
    size = min(block, frames)  # a sound shorter than a block is measured whole
    count = frames // size
    blocks = x[:, : count * size].astype(np.float64).reshape(x.shape[0], count, size)
    # Per channel, and the quietest channel's: one loud channel does not lift the floor of the
    # others (the filter then reduces each channel against that one floor).
    power = np.mean(blocks**2, axis=2)
    level = float(np.min(np.percentile(power, DENOISE_FLOOR_PERCENTILE, axis=1)))
    return 10.0 * math.log10(level) if level > 1e-12 else -120.0


def denoise_floor_db(x: dsp.Audio, sample_rate: int, p: DenoiseParams) -> float:
    if not p.auto_floor:
        return p.floor_db
    measured = noise_floor_db(x, sample_rate) + DENOISE_AUTO_MARGIN_DB
    return min(max(measured, DENOISE_FLOOR_RANGE[0]), DENOISE_FLOOR_RANGE[1])


def denoise_graph(p: DenoiseParams, floor_db: float) -> str:
    lo, hi = DENOISE_FLOOR_RANGE
    return f"afftdn=nr={_opt(p.reduction_db, 0.01, 97)}:nf={_opt(floor_db, lo, hi)}"


def _denoise(x: dsp.Audio, sr: int, p: DenoiseParams) -> Processed:
    floor = denoise_floor_db(x, sr, p)
    frames = x.shape[1]
    if frames == 0:
        return Processed(x.copy(), {"floor_db": floor})
    # The lead-in in front, and the filter's latency's worth of the end mirrored behind so its
    # late output still covers the sound's last frames; then the sound's own span is cut out.
    lead, late = int(sr * DENOISE_LEAD_IN_MS / 1000.0), denoise_latency_frames(sr)
    padded = np.pad(x, ((0, 0), (lead, late)), mode="symmetric")
    out = run_filter(padded, sr, denoise_graph(p, floor))[:, lead + late : lead + late + frames]
    return Processed(np.ascontiguousarray(out), {"floor_db": floor})


# ----- Presets -----
# Common studio starting points, set by ear from there. Thresholds are absolute levels, so they
# suit sound that peaks near 0 dBFS; quieter sound needs a lower threshold.


def _comp(
    threshold_db: float,
    ratio: float,
    attack_ms: float,
    release_ms: float,
    knee_db: float,
    detection: str,
    mix_pct: float = 100.0,
) -> dict[str, object]:
    return {
        "threshold_db": threshold_db,
        "ratio": ratio,
        "attack_ms": attack_ms,
        "release_ms": release_ms,
        "knee_db": knee_db,
        "mix_pct": mix_pct,
        "auto_makeup": True,
        "detection": detection,
    }


COMPRESSOR_PRESETS = (
    Preset("Vocal smooth", _comp(-24.0, 3.0, 25.0, 300.0, 9.0, "rms")),
    Preset("Vocal fast", _comp(-18.0, 4.0, 1.0, 60.0, 3.0, "peak")),
    Preset("Punch", _comp(-24.0, 4.0, 30.0, 120.0, 3.0, "peak")),
    Preset("Sustain", _comp(-40.0, 6.0, 0.5, 80.0, 6.0, "peak")),
    Preset("Pumping", _comp(-30.0, 10.0, 5.0, 180.0, 0.0, "peak")),
    Preset("Parallel", _comp(-36.0, 10.0, 1.0, 100.0, 0.0, "peak", mix_pct=40.0)),
)


def _gate_p(
    threshold_db: float,
    ratio: float,
    range_db: float,
    attack_ms: float,
    release_ms: float,
    knee_db: float,
) -> dict[str, object]:
    return {
        "threshold_db": threshold_db,
        "ratio": ratio,
        "range_db": range_db,
        "attack_ms": attack_ms,
        "release_ms": release_ms,
        "knee_db": knee_db,
    }


GATE_PRESETS = (
    Preset("Gentle expander", _gate_p(-50.0, 2.0, 12.0, 2.0, 200.0, 6.0)),
    Preset("Dialogue", _gate_p(-45.0, 4.0, 20.0, 1.0, 150.0, 6.0)),
    Preset("Tight hits", _gate_p(-30.0, 20.0, 60.0, 0.1, 50.0, 0.0)),
    Preset("Hard gate", _gate_p(-40.0, 20.0, 80.0, 0.5, 120.0, 0.0)),
)


def _deess_p(
    intensity_pct: float, max_reduction_db: float, frequency_hz: float
) -> dict[str, object]:
    return {
        "intensity_pct": intensity_pct,
        "max_reduction_db": max_reduction_db,
        "frequency_hz": frequency_hz,
    }


# Frequency is where the reduced range starts, so it sits below the sibilance itself.
DEESSER_PRESETS = (
    Preset("Gentle", _deess_p(30.0, 6.0, 5000.0)),
    Preset("Lower voice", _deess_p(50.0, 10.0, 4000.0)),
    Preset("Higher voice", _deess_p(50.0, 10.0, 5500.0)),
    Preset("Strong", _deess_p(75.0, 18.0, 4500.0)),
)


def _limit_p(
    drive_db: float, ceiling_db: float, attack_ms: float, release_ms: float
) -> dict[str, object]:
    return {
        "drive_db": drive_db,
        "ceiling_db": ceiling_db,
        "attack_ms": attack_ms,
        "release_ms": release_ms,
    }


DENOISE_PRESETS = (
    Preset("Light", {"reduction_db": 6.0, "auto_floor": True}),
    Preset("Medium", {"reduction_db": 12.0, "auto_floor": True}),
    Preset("Strong", {"reduction_db": 24.0, "auto_floor": True}),
)

LIMITER_PRESETS = (
    Preset("Catch peaks", _limit_p(0.0, -1.0, 5.0, 50.0)),
    Preset("Louder", _limit_p(6.0, -1.0, 5.0, 100.0)),
    Preset("Loudest", _limit_p(12.0, -1.0, 2.0, 60.0)),
    Preset("Smooth", _limit_p(3.0, -1.0, 20.0, 400.0)),
)


FILTER_MODULES: list[ModuleDef] = [
    ModuleDef(
        "compressor",
        1,
        "Compressor",
        "Turn loud parts down to even out the dynamics; makeup gain brings the level back up.",
        CompressorParams,
        _compressor,
        category="Dynamics",
        presets=COMPRESSOR_PRESETS,
        delta=True,
        trace=compressor_trace,
        mix=True,
    ),
    ModuleDef(
        "de_esser",
        1,
        "De-esser",
        "Tame harsh, hissing high frequencies (sibilance) when they get loud.",
        DeEsserParams,
        _deesser,
        category="Cleanup",
        presets=DEESSER_PRESETS,
        delta=True,
        trace=deesser_trace,
        tables={
            "ref_rate": DEESS_REF_RATE,
            "frequency_table": [list(row) for row in DEESS_FREQ_TABLE],
        },
        mix=True,
    ),
    ModuleDef(
        "gate",
        1,
        "Gate",
        "Turn quiet parts down or off: noise between sounds, tails, room spill.",
        GateParams,
        _gate,
        category="Dynamics",
        presets=GATE_PRESETS,
        delta=True,
        trace=gate_trace,
        mix=True,
    ),
    ModuleDef(
        "limiter",
        1,
        "Limiter",
        "Hold every peak under a ceiling; drive pushes the sound into it to make it louder.",
        LimiterParams,
        _limiter,
        category="Dynamics",
        presets=LIMITER_PRESETS,
        delta=True,
        trace=limiter_trace,
        mix=True,
    ),
    ModuleDef(
        "de_noise",
        1,
        "De-noise",
        "Turn down steady background noise such as hiss, hum and room tone.",
        DenoiseParams,
        _denoise,
        category="Cleanup",
        presets=DENOISE_PRESETS,
        delta=True,
        mix=True,
    ),
]
