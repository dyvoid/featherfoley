"""Variations: round-robin takes made from one sound (ADR 0035, on the backend per ADR 0029).

A take is fully described by the sound it is made from, the spec, the batch seed and its index
in the batch: the same four always give the same take. A re-roll is the same index under a new
batch seed.

The batch is designed before any audio is touched (`plan_batch`): each varied setting (pitch,
level, tone, attack, timing) gets evenly spaced slots across [-1, 1], shuffled per setting, and
of DESIGN_DRAWS such shuffles the one whose closest pair of takes is farthest apart is kept. So
every take stays inside the spec's ranges and no two takes clump.

How one take is made (`make_take`):

1. Find the hit: the onset (the first sample reaching ONSET_SHARE of the peak) and HIT_MS after.
   Everything after the hit is the body.
2. Resample along a pitch curve: the take's pitch offset, plus a slow zero-mean drift over the
   body only (movement). In the natural style that is the take: pitch and length move together.
3. Fixed length: the resampled hit is kept as it is and only the body is stretched back (WSOLA,
   `pitch.wsola_stretch`), so the attack is never stretched and the take is the source's length.
4. Timing: the body is moved a few ms against the hit, across a JOIN_MS crossfade.
5. Tail: past the hit, the tail crossfades to a copy through the take's own flat-magnitude,
   random-phase filter, so the tails of overlapping takes do not comb against each other.
6. Level for the whole take, plus the attack's own level on the hit.
7. A bright/dark tilt (a low and a high shelf in opposite directions), leaning with the level.
8. A peak ceiling, so no take clips.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from scipy.signal import fftconvolve

from . import dsp
from .pitch import wsola_stretch
from .variation_spec import MAX_TAKES, VariationSpec

F64 = npt.NDArray[np.float64]

#: The varied settings, in the order of a plan's slots.
DIMS = ("pitch", "level", "tone", "attack", "timing")
#: Shuffles drawn per batch; the most evenly spread one is kept.
DESIGN_DRAWS = 24
#: How far a slot may move inside its own stratum (share of the stratum's width).
SLOT_JITTER = 0.5
#: Share of the tilt that follows the take's level (a harder hit is brighter).
TONE_FOLLOWS_LEVEL = 0.6

#: Points on the movement curve along the source; the take cards draw CURVE_BINS of them.
CURVE_STEPS = 256
CURVE_BINS = 64
#: Peak ceiling of every take (dBFS).
CEILING_DBFS = -0.2
#: The onset is the first sample reaching this share of the sound's peak.
ONSET_SHARE = 0.25
#: The hit: this long after the onset.
HIT_MS = 30.0
#: Crossfade between the hit and the body (also how the attack level fades out).
JOIN_MS = 20.0
#: Movement fades in over this long after the hit.
MOVEMENT_RAMP_MS = 40.0
#: Control points of the movement curve over the body.
MOVEMENT_POINTS = 4
#: The tail's decorrelation filter: at least DECOR_MS long, its phase a smooth curve through
#: DECOR_POINTS random points over the spectrum, up to ±DECOR_RAD radians at tail 100%. The
#: tail crossfades to the filtered copy over TAIL_RAMP_MS after the join.
DECOR_MS = 40.0
DECOR_POINTS = 48
DECOR_RAD = 10.0
TAIL_RAMP_MS = 60.0
#: Tilt shelves (Hz): the low one goes down as the high one goes up.
TILT_LOW_HZ = 250.0
TILT_HIGH_HZ = 2500.0
#: Shortest source a take is made from (shorter ones are returned unchanged).
MIN_FRAMES = 64

_SEED_MASK = 0xFFFFFFFF
_SEED_STEP = 0x85EBCA6B


@dataclass(frozen=True)
class Take:
    index: int
    seed: int
    audio: dsp.Audio
    #: Overall pitch shift (semitones).
    semitones: float
    #: Take length / source length.
    length_ratio: float
    level_db: float
    #: Tilt: the high shelf's gain is +tilt_db / 2, the low shelf's -tilt_db / 2.
    tilt_db: float
    attack_db: float
    timing_ms: float
    #: Pitch and level over the take in [-1, 1] of the spec's ranges, CURVE_BINS points each,
    #: drawn over the take's waveform.
    pitch_curve: list[float]
    volume_curve: list[float]


@dataclass(frozen=True)
class Plan:
    """One take of a batch: its index, its own seed and its slot per setting, each in [-1, 1]."""

    index: int
    seed: int
    slots: tuple[float, ...]

    def slot(self, dim: str) -> float:
        return self.slots[DIMS.index(dim)]


def _min_distance(design: F64) -> float:
    diff = design[:, None, :] - design[None, :, :]
    d = np.sqrt((diff**2).sum(axis=2))
    d[np.diag_indices(len(design))] = np.inf
    return float(d.min())


def plan_batch(count: int, batch_seed: int) -> list[Plan]:
    """The takes of a batch: a Latin hypercube over the varied settings, the most evenly spread
    of DESIGN_DRAWS drawn from the seed."""
    count = max(1, min(MAX_TAKES, count))
    rng = np.random.default_rng(batch_seed & _SEED_MASK)
    dims = len(DIMS)
    if count == 1:
        design = rng.uniform(-1, 1, (1, dims))
    else:
        width = 2 / count
        centres = -1 + width * (np.arange(count) + 0.5)
        best: F64 | None = None
        best_score = -1.0
        for _ in range(DESIGN_DRAWS):
            cand = np.empty((count, dims))
            for d in range(dims):
                jitter = (rng.random(count) - 0.5) * width * SLOT_JITTER
                cand[:, d] = centres[rng.permutation(count)] + jitter
            score = _min_distance(cand)
            if score > best_score:
                best, best_score = cand, score
        assert best is not None
        design = best
    design = np.clip(design, -1, 1)
    return [
        Plan(i, (batch_seed + (i + 1) * _SEED_STEP) & _SEED_MASK, tuple(map(float, design[i])))
        for i in range(count)
    ]


def take_name(base: str, index: int) -> str:
    """A take's file name (without extension): the base name and its number from 01."""
    return f"{base}_var_{index + 1:02d}"


def new_seed() -> int:
    return int(np.random.default_rng().integers(0, _SEED_MASK + 1))


def generate(
    audio: dsp.Audio,
    sr: int,
    spec: VariationSpec,
    batch_seed: int,
    indices: list[int] | None = None,
) -> list[Take]:
    """The batch's takes (all of them, or only `indices`)."""
    plans = plan_batch(spec.count, batch_seed)
    if indices is not None:
        wanted = set(indices)
        plans = [p for p in plans if p.index in wanted]
    return [make_take(audio, sr, spec, p) for p in plans]


# ----- Curves and windows -----


def catmull_rom(pts: F64, t: F64) -> F64:
    """A Catmull-Rom spline through `pts`, evenly spaced over [0, 1], at `t`."""
    n = len(pts)
    if n == 1:
        return np.full_like(t, pts[0])
    scaled = np.clip(t, 0, 1) * (n - 1)
    i = np.minimum(n - 2, np.floor(scaled).astype(int))
    u = scaled - i
    p0 = pts[np.maximum(0, i - 1)]
    p1 = pts[i]
    p2 = pts[np.minimum(n - 1, i + 1)]
    p3 = pts[np.minimum(n - 1, i + 2)]
    return 0.5 * (
        2 * p1
        + (-p0 + p2) * u
        + (2 * p0 - 5 * p1 + 4 * p2 - p3) * u**2
        + (-p0 + 3 * p1 - 3 * p2 + p3) * u**3
    )


def find_hit(audio: dsp.Audio, sr: int) -> tuple[int, int]:
    """The onset and the end of the hit, in frames."""
    level = np.abs(audio).max(axis=0)
    peak = float(level.max()) if level.size else 0.0
    n = audio.shape[1]
    if peak <= 0:
        return 0, min(n, round(HIT_MS * sr / 1000))
    onset = int(np.argmax(level >= peak * ONSET_SHARE))
    return onset, min(n, onset + round(HIT_MS * sr / 1000))


def _ramp(n: int, start: int, length: int) -> F64:
    """0 before `start`, a cosine rise over `length` frames, 1 after."""
    x = (np.arange(n, dtype=np.float64) - start) / max(1, length)
    return np.asarray(dsp.fade_in_gain("cosine", np.clip(x, 0, 1)), dtype=np.float64)


# ----- Signal -----


def _hermite(ch: npt.NDArray[np.float32], pos: F64) -> F64:
    """4-point cubic Hermite interpolation of `ch` at fractional positions."""
    n = len(ch)
    i = np.floor(pos).astype(np.int64)
    f = pos - i
    x = ch.astype(np.float64)
    xm1 = x[np.clip(i - 1, 0, n - 1)]
    x0 = x[np.clip(i, 0, n - 1)]
    x1 = x[np.clip(i + 1, 0, n - 1)]
    x2 = x[np.clip(i + 2, 0, n - 1)]
    c = (x1 - xm1) * 0.5
    v = x0 - x1
    w = c + v
    a = w + v + (x2 - x0) * 0.5
    b = w + a
    return ((a * f - b) * f + c) * f + x0


def _read_positions(rate_at: F64, src_len: int) -> F64:
    """Where each output sample reads the source when the read speed follows `rate_at` (the
    rate along the source, CURVE_STEPS points): output time is the integral of 1/rate over
    the source, inverted. Stops before the last source sample."""
    end = src_len - 1
    grid = np.arange(end + 1, dtype=np.float64)
    rate = np.interp(grid / max(1, end), np.linspace(0, 1, len(rate_at)), rate_at)
    # Output samples spent per source sample (trapezoids between grid points).
    dt = 0.5 * (1 / rate[:-1] + 1 / rate[1:])
    out_time = np.concatenate(([0.0], np.cumsum(dt)))
    n_out = int(math.floor(out_time[-1] - 1e-9)) + 1
    return np.interp(np.arange(n_out, dtype=np.float64), out_time, grid)


def _fit(x: dsp.Audio, n: int) -> dsp.Audio:
    """`x` cut or padded with silence to `n` frames."""
    if x.shape[1] >= n:
        return x[:, :n]
    return np.pad(x, ((0, 0), (0, n - x.shape[1])))


def _keep_length(y: dsp.Audio, sr: int, hit_end: int, n: int) -> dsp.Audio:
    """`y` brought to `n` frames by stretching the body only: the hit stays as it was resampled,
    and a short crossfade joins it to the stretched body."""
    if y.shape[1] == n:
        return y
    xf = min(round(0.005 * sr), hit_end)
    start = hit_end - xf
    body = y[:, start:]
    want = n - start
    if body.shape[1] < 16 or want < 16:
        return _fit(y, n)
    stretched = _fit(wsola_stretch(body, sr, want / body.shape[1]), want)
    out = np.empty((y.shape[0], n), dtype=np.float32)
    out[:, :start] = y[:, :start]
    if xf > 0:
        fade = np.linspace(0, 1, xf, dtype=np.float32)
        out[:, start:hit_end] = y[:, start:hit_end] * (1 - fade) + stretched[:, :xf] * fade
    out[:, hit_end:] = stretched[:, xf:]
    return out


def _decorrelator(rng: np.random.Generator, sr: int, strength: float) -> F64:
    """A flat-magnitude filter whose phase wanders smoothly over frequency: it keeps every
    frequency's level (a ringing partial too) but gives the take's tail its own fine
    structure, so the tails of two takes do not comb against each other when they overlap.
    Its delay is half its length; the caller takes that out. `strength` 0 is a plain delay."""
    n = 1 << max(8, math.ceil(math.log2(DECOR_MS * sr / 1000)))
    bins = n // 2 + 1
    lead = n // 2
    grid = np.linspace(0, 1, bins)
    wander = catmull_rom(rng.uniform(-1, 1, DECOR_POINTS), grid) * DECOR_RAD * strength
    phase = -np.pi * grid * lead + (wander - wander[0])
    phase[-1] = np.round(phase[-1] / np.pi) * np.pi  # real at Nyquist
    h = np.fft.irfft(np.exp(1j * phase), n)
    # The wander spreads the response a few ms around its centre; fade the far ends anyway.
    edge = n // 8
    taper = np.ones(n)
    taper[:edge] = dsp.fade_in_gain("cosine", np.linspace(0, 1, edge))
    taper[-edge:] = dsp.fade_out_gain("cosine", np.linspace(0, 1, edge))
    return np.asarray(h * taper, dtype=np.float64)


def _take_cents(slot: float, spec: VariationSpec) -> float:
    """The take's pitch offset from its slot. Snapped to notes, the batch's takes take distinct
    whole semitones, evenly spread over the range, while there are enough of them; past that,
    each rounds to the nearest."""
    if not spec.snap_to_notes:
        return slot * spec.pitch_cents
    reach = int(spec.pitch_cents // 100)
    n = spec.count
    if reach == 0:
        return 0.0
    if 1 < n <= 2 * reach + 1:
        # The slot's stratum is the take's rank in the batch (see plan_batch).
        rank = min(n - 1, int((slot + 1) / 2 * n))
        return 100.0 * round(-reach + 2 * reach * rank / (n - 1))
    return 100.0 * round(slot * reach)


def make_take(audio: dsp.Audio, sr: int, spec: VariationSpec, plan: Plan) -> Take:
    rng = np.random.default_rng(plan.seed)
    n = audio.shape[1]

    cents = _take_cents(plan.slot("pitch"), spec)
    level_db = plan.slot("level") * spec.level_db
    lean = TONE_FOLLOWS_LEVEL * plan.slot("level") + (1 - TONE_FOLLOWS_LEVEL) * plan.slot("tone")
    tilt_db = lean * spec.tone_db
    attack_db = plan.slot("attack") * spec.attack_db
    timing_ms = plan.slot("timing") * spec.timing_ms

    if n < MIN_FRAMES:
        return Take(
            plan.index,
            plan.seed,
            audio.copy(),
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            [0.0] * CURVE_BINS,
            [0.0] * CURVE_BINS,
        )

    # 1. The hit.
    _, hit_end = find_hit(audio, sr)

    # 2. The pitch curve along the source: the offset, and zero-mean movement over the body.
    t = np.linspace(0, 1, CURVE_STEPS)
    src_frames = t * (n - 1)
    body = np.asarray(
        dsp.fade_in_gain(
            "cosine",
            np.clip((src_frames - hit_end) / max(1.0, MOVEMENT_RAMP_MS * sr / 1000), 0, 1),
        ),
        dtype=np.float64,
    )
    shape = np.clip(catmull_rom(rng.uniform(-1, 1, MOVEMENT_POINTS), t), -1, 1) * body
    if body.sum() > 0:
        shape = shape - body * (shape.sum() / body.sum())
    drift = shape * spec.movement_cents
    rate = 2 ** ((cents + drift) / 1200)

    if np.all(np.abs(rate - 1) < 1e-6):
        y = audio.astype(np.float32, copy=True)
        hit_out = hit_end
    else:
        pos = _read_positions(rate, n)
        y = np.stack([_hermite(ch, pos) for ch in audio]).astype(np.float32)
        hit_out = int(min(y.shape[1], np.searchsorted(pos, hit_end)))

    # 3. Fixed length: stretch the body only.
    if spec.pitch_style == "fixed_length":
        y = _keep_length(y, sr, hit_out, n)
    m = y.shape[1]

    # 4. Timing: the body against the hit, across the join.
    join = max(1, round(JOIN_MS * sr / 1000))
    w_hit = 1 - _ramp(m, hit_out, join)
    shift = round(timing_ms * sr / 1000)
    if shift != 0:
        hit_part = y * w_hit.astype(np.float32)
        body_part = y - hit_part
        if shift > 0:
            body_part = np.pad(body_part, ((0, 0), (shift, 0)))[:, :m]
            tail_fade = min(m, round(0.005 * sr))
            body_part[:, m - tail_fade :] *= np.linspace(1, 0, tail_fade, dtype=np.float32)
        else:
            body_part = np.pad(body_part[:, -shift:], ((0, 0), (0, -shift)))
        y = hit_part + body_part

    # 5. Tail: crossfade to the take's own decorrelated copy after the join.
    if spec.tail_pct > 0.5:
        h = _decorrelator(rng, sr, spec.tail_pct / 100)
        lead = len(h) // 2
        wet = fftconvolve(y.astype(np.float64), h[None, :], axes=1)[:, lead : lead + m]
        mix = _ramp(m, hit_out + join, round(TAIL_RAMP_MS * sr / 1000))
        y = ((1 - mix) * y + mix * wet).astype(np.float32)

    # 6. Level, and the attack's own level on the hit.
    gain_db = level_db + attack_db * w_hit
    y = (y * 10 ** (gain_db / 20)).astype(np.float32)

    # 7. Tilt.
    if abs(tilt_db) > 0.05 and sr >= 4 * TILT_HIGH_HZ:
        stages = [
            dsp.low_shelf(TILT_LOW_HZ, -tilt_db / 2, math.sqrt(0.5), sr),
            dsp.high_shelf(TILT_HIGH_HZ, tilt_db / 2, math.sqrt(0.5), sr),
        ]
        y = dsp.apply_biquads(y, stages)

    # 8. Peak ceiling.
    peak = dsp.peak_of(y)
    ceiling = dsp.db_to_factor(CEILING_DBFS)
    if peak > ceiling:
        y = dsp.scale(y, ceiling / peak)

    # Display curves, in [-1, 1] of the spec's ranges, over the take.
    pick = np.linspace(0, CURVE_STEPS - 1, CURVE_BINS).round().astype(int)
    pitch_span = max(1.0, spec.pitch_cents + spec.movement_cents)
    pitch_curve = np.clip((cents + drift[pick]) / pitch_span, -1, 1)
    level_span = max(0.1, spec.level_db + spec.attack_db)
    at = np.linspace(0, m - 1, CURVE_BINS).round().astype(int)
    volume_curve = np.clip(gain_db[at] / level_span, -1, 1)

    return Take(
        index=plan.index,
        seed=plan.seed,
        audio=y,
        semitones=float(cents / 100),
        length_ratio=m / n,
        level_db=round(float(level_db), 2),
        tilt_db=round(float(tilt_db), 2),
        attack_db=round(float(attack_db), 2),
        timing_ms=round(float(timing_ms), 2),
        pitch_curve=pitch_curve.tolist(),
        volume_curve=volume_curve.tolist(),
    )
