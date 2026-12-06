"""Variations: round-robin takes made from one sound (ADR 0029).

A take is fully described by the sound it is made from, the spec, the batch seed and its index
in the batch: the same four always give the same take. A batch spreads its takes evenly over
the pitch range (stratified slots in shuffled order), so no two takes clump together; a re-roll
is the same index under a new batch seed.

How one take is made:

1. A global pitch shift per take from its slot (Melodic mode keeps the key: micro-detune at low
   settings, consonant scale steps above them).
2. A "strike force" per take that couples loudness, attack snap and brightness, as a harder
   hit is louder and brighter.
3. Internal drift and volume curves (Catmull-Rom splines through random points), faded out at
   the protected start and end. The drift's mean is removed, so it bends the pitch over time
   without changing the length.
4. Resampling along that pitch curve, with the volume curve and the attack snap applied.
5. A pitch-preserving stretch (WSOLA, `pitch.wsola_stretch`) to the source length times the
   take's length variation.
6. A tone filter (the EQ module's shelves and bell) for the strike brightness, a resonance
   moved per take and, optionally, formant compensation for the pitch shift.
7. A peak ceiling, so no take clips.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from . import dsp
from .modules import BellBand, EqParams, ToneBand, eq_stages
from .pitch import wsola_stretch
from .variation_spec import MAX_TAKES, VariationSpec

F64 = npt.NDArray[np.float64]

#: Points on the internal curves; the take cards draw CURVE_BINS of them.
CURVE_STEPS = 256
CURVE_BINS = 64
PEAK_BINS = 64
#: Peak ceiling of every take (dBFS).
CEILING_DBFS = -0.2
#: Length of the attack snap, from the start of the take.
ATTACK_S = 0.032
#: Largest global shift and internal drift at 100% (semitones).
MAX_SHIFT_ST = 3.5
MAX_DRIFT_ST = {"foley": 3.5, "melodic": 0.6}
#: Largest strike level and volume-curve swing at 100% (dB).
MAX_STRIKE_DB = 2.2
MAX_SWELL_DB = 5.5
MAX_ATTACK_DB = 4.5
#: Largest tone change per band at 100% (dB).
MAX_TONE_DB = 6.0
#: Melodic mode: at or below this pitch setting takes are only detuned, above it they snap.
MELODIC_DETUNE_UP_TO = 0.45
MELODIC_DETUNE = 0.18
MELODIC_STEPS = (-12, -7, -5, -4, -3, -2, 0, 2, 3, 4, 5, 7, 12)
#: Shortest source a take is made from (shorter ones are returned unchanged).
MIN_FRAMES = 4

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
    #: Tone change in dB: low shelf, resonance, high shelf.
    tone_db: tuple[float, float, float]
    #: The drift and volume curves in [-1, 1], CURVE_BINS points each, for display.
    pitch_curve: list[float]
    volume_curve: list[float]
    #: Peak envelope of the first channel in [0, 1], PEAK_BINS bins, for display.
    peaks: list[float]


@dataclass(frozen=True)
class Plan:
    """One take of a batch: its index, its own seed and its pitch slot in [-1, 1]."""

    index: int
    seed: int
    slot: float


def plan_batch(count: int, batch_seed: int) -> list[Plan]:
    """The takes of a batch: evenly spaced pitch slots in an order shuffled by the seed."""
    count = max(1, min(MAX_TAKES, count))
    rng = np.random.default_rng(batch_seed & _SEED_MASK)
    slots = [0.0] if count == 1 else [-1 + 2 * (i + 0.5) / count for i in range(count)]
    order = rng.permutation(count)
    return [
        Plan(i, (batch_seed + (i + 1) * _SEED_STEP) & _SEED_MASK, slots[int(order[i])])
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


# ----- Curves -----


def protection_mask(t: F64, start_pct: float, end_pct: float) -> F64:
    """0 at protected ends, rising along a cosine fade to 1 inside; `t` in [0, 1]."""
    s = max(0.0, min(0.5, start_pct / 100))
    e = max(0.0, min(0.5, end_pct / 100))
    m = np.ones_like(t)
    if s > 1e-4:
        head = t < s
        m[head] *= dsp.fade_in_gain("cosine", t[head] / s)
    if e > 1e-4:
        tail = t > 1 - e
        m[tail] *= dsp.fade_out_gain("cosine", (t[tail] - (1 - e)) / e)
    return m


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


def _melodic(raw_st: float, pitch_norm: float) -> float:
    if pitch_norm <= MELODIC_DETUNE_UP_TO:
        return raw_st * MELODIC_DETUNE
    return float(min(MELODIC_STEPS, key=lambda s: abs(s - raw_st)))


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


def _peaks(ch: npt.NDArray[np.float32], bins: int = PEAK_BINS) -> list[float]:
    n = len(ch)
    if n == 0:
        return [0.0] * bins
    a = np.abs(ch.astype(np.float64))
    top = max(0.001, float(a.max()))
    edges = [(b * n) // bins for b in range(bins + 1)]
    out = []
    for b in range(bins):
        s0 = edges[b]
        s1 = max(s0 + 1, edges[b + 1])
        out.append(min(1.0, float(a[s0:s1].max()) / top) if s0 < n else 0.0)
    return out


def make_take(audio: dsp.Audio, sr: int, spec: VariationSpec, plan: Plan) -> Take:
    rng = np.random.default_rng(plan.seed)

    def signed() -> float:
        return float(rng.random()) * 2 - 1

    points = max(2, min(16, spec.control_points))
    pitch_norm = spec.pitch_shift / 100
    drift_norm = spec.drift_amount / 100
    vol_norm = spec.volume_amount / 100
    tone_norm = spec.tone_spread / 100
    snap_norm = spec.attack_snap / 100
    len_norm = spec.length_spread_pct / 100

    # 1. The take's overall pitch, from its slot with a little jitter.
    bias = max(-1.0, min(1.0, plan.slot + signed() * 0.18))
    raw_st = bias * MAX_SHIFT_ST * pitch_norm
    semitones = _melodic(raw_st, pitch_norm) if spec.mode == "melodic" else raw_st

    # 2. Strike force in [-1, 1]: loudness, attack snap and brightness follow it.
    force = max(-1.0, min(1.0, signed() * 0.7 + bias * 0.3))

    # 3. Drift and volume curves, protected at the ends; the drift's mean removed.
    drift_pts = np.empty(points)
    vol_pts = np.empty(points)
    for p in range(points):
        drift_pts[p] = signed()
        vol_pts[p] = signed()
    t = np.arange(CURVE_STEPS, dtype=np.float64) / (CURVE_STEPS - 1)
    mask = protection_mask(t, spec.protect_start_pct, spec.protect_end_pct)
    drift = catmull_rom(drift_pts, t) * mask
    vol = drift.copy() if spec.link_pitch_and_volume else catmull_rom(vol_pts, t) * mask
    drift = (drift - drift.mean() * mask) * drift_norm

    pick = np.minimum(
        CURVE_STEPS - 1, np.rint(np.arange(CURVE_BINS) / (CURVE_BINS - 1) * (CURVE_STEPS - 1))
    ).astype(int)
    shown_shift = max(-0.85, min(0.85, semitones / 4.0))
    pitch_curve = np.clip(shown_shift * 0.55 + drift[pick] * 0.85, -1, 1)
    volume_curve = np.clip((force * 0.35 + vol[pick] * 0.75) * vol_norm, -1, 1)

    src_len = audio.shape[1]
    if src_len < MIN_FRAMES:
        return Take(
            plan.index,
            plan.seed,
            audio.copy(),
            0.0,
            1.0,
            (0.0, 0.0, 0.0),
            pitch_curve.tolist(),
            volume_curve.tolist(),
            [0.0] * PEAK_BINS,
        )

    # 4. Resample along the pitch curve, the mean rate set by the overall shift.
    length_mult = 1 + signed() * len_norm
    mean_rate = max(0.45, min(2.2, 2 ** (semitones / 12)))
    rate = mean_rate * 2 ** (drift * MAX_DRIFT_ST[spec.mode] / 12)
    rate = np.clip(rate * (mean_rate / rate.mean()), 0.35, 2.6)
    gain_db = force * MAX_STRIKE_DB * vol_norm + vol * MAX_SWELL_DB * vol_norm

    attack_db = (force * 0.55 + signed() * 0.45) * MAX_ATTACK_DB * snap_norm
    pos = _read_positions(rate, src_len)
    curve_x = np.linspace(0, 1, CURVE_STEPS)
    gain = 10 ** (np.interp(pos / max(1, src_len - 1), curve_x, gain_db) / 20)
    attack_n = max(1, round(sr * ATTACK_S))
    if abs(attack_db) > 0.05:
        n = min(attack_n, len(gain))
        env = 1 - np.arange(n) / attack_n
        gain[:n] *= 10 ** (attack_db * env / 20)
    moved = np.stack([_hermite(ch, pos) * gain for ch in audio]).astype(np.float32)

    # 5. The length: the source's times the length variation, whatever the pitch did.
    target = max(16, round(src_len * length_mult))
    out = wsola_stretch(moved, sr, target / max(1, moved.shape[1]))
    # The stretch leaves a sound within 0.2% of the target alone: cut or pad it to exactly that.
    out = (
        out[:, :target]
        if out.shape[1] >= target
        else np.pad(out, ((0, 0), (0, target - out.shape[1])))
    )

    # 6. Tone: strike brightness, a moved resonance, formant compensation.
    low_db = mid_db = high_db = 0.0
    mid_hz = 1200.0
    if tone_norm > 0.01:
        top = MAX_TONE_DB * tone_norm
        tilt = force * 0.55 + signed() * 0.45
        high_db += tilt * top
        low_db += (-tilt * 0.4 + signed() * 0.6) * top * 0.8
        mid_db += signed() * top * 0.9
        mid_hz = float(round(550 + float(rng.random()) * 2600))
    mid_q = 1.1 + float(rng.random()) * 1.2
    if spec.preserve_formants and abs(semitones) > 0.15:
        comp = max(-5.5, min(5.5, semitones * 0.65))
        low_db += comp * 0.75
        mid_db -= comp * 0.35
        high_db -= comp * 0.85
    eq = EqParams(
        low=ToneBand(on=True, freq_hz=120.0, gain_db=low_db, q=math.sqrt(0.5)),
        mid=BellBand(on=True, freq_hz=mid_hz, gain_db=mid_db, q=mid_q),
        high=ToneBand(on=True, freq_hz=4500.0, gain_db=high_db, q=math.sqrt(0.5)),
    )
    out = dsp.apply_biquads(out, eq_stages(eq, sr))

    # 7. Peak ceiling.
    peak = dsp.peak_of(out)
    ceiling = dsp.db_to_factor(CEILING_DBFS)
    if peak > ceiling:
        out = dsp.scale(out, ceiling / peak)

    return Take(
        index=plan.index,
        seed=plan.seed,
        audio=out,
        semitones=float(semitones),
        length_ratio=out.shape[1] / src_len,
        tone_db=(round(low_db, 1), round(mid_db, 1), round(high_db, 1)),
        pitch_curve=pitch_curve.tolist(),
        volume_curve=volume_curve.tolist(),
        peaks=_peaks(out[0]),
    )
