"""Signal processing for the Studio effects modules (ADR 0011).

First ported from the browser's chain, and kept sample-compatible with it: tests compare against
its recorded output (`tests/fixtures/fx/`). Audio is float32, shaped (channels, frames);
functions return new arrays and never write into their input.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
import numpy.typing as npt
from scipy import signal

Audio = npt.NDArray[np.float32]
FadeCurve = Literal["linear", "equal-power", "cosine"]


def js_round(x: float) -> int:
    """`Math.round`: halves round up (Python's `round` rounds them to even)."""
    return math.floor(x + 0.5)


def ms_to_samples(ms: float, sample_rate: int) -> int:
    return js_round(ms / 1000.0 * sample_rate)


def peak_of(x: Audio) -> float:
    return float(np.max(np.abs(x))) if x.size else 0.0


def encode_audio(audio: Audio, fmt: Literal["f32", "i16"]) -> tuple[bytes, float]:
    """Planar body bytes and the i16 scale (1.0 for f32)."""
    if fmt == "f32":
        return np.ascontiguousarray(audio, dtype="<f4").tobytes(), 1.0
    peak = peak_of(audio)
    s = peak if peak > 0 else 1.0
    ints = np.rint(audio.astype(np.float64) * (32767.0 / s)).astype("<i2")
    return ints.tobytes(), s


# ----- Level -----


def applied_factor(factor: float) -> float:
    """The factor `scale` really applies: within 1e-4 of unity it leaves the audio as it is."""
    return 1.0 if abs(factor - 1.0) <= 1e-4 else factor


def scale(x: Audio, factor: float) -> Audio:
    if applied_factor(factor) == 1.0:
        return x.copy()
    with np.errstate(over="ignore"):
        return (x.astype(np.float64) * factor).astype(np.float32)


def db_to_factor(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def normalize_factor(x: Audio, target_dbfs: float) -> float:
    """The factor that puts the peak on `target_dbfs`; 1 for (near) silence."""
    peak = peak_of(x)
    return 1.0 if peak <= 1e-6 else db_to_factor(target_dbfs) / peak


#: The level change a card shows is measured over blocks this long (ms).
LEVEL_BLOCK_MS = 50.0
#: A block of the input counts as sound, not silence, when its RMS is above this (dBFS) ...
LEVEL_ABS_GATE_DBFS = -70.0
#: ... and no more than this many dB under the input's loudest block.
LEVEL_REL_GATE_DB = 40.0


def _block_power(x: Audio, block: int) -> npt.NDArray[np.float64]:
    """Mean square per block over all channels; a short tail block counts as a block."""
    sq = np.square(x.astype(np.float64)).mean(axis=0)
    n = sq.shape[0]
    edges = np.arange(0, n, block)
    sums = np.add.reduceat(sq, edges)
    sizes = np.diff(np.append(edges, n))
    return sums / sizes


def level_change_db(x_in: Audio, x_out: Audio, sample_rate: int) -> float | None:
    """How much louder (dB, RMS) `x_out` is than `x_in` over the input's non-silent blocks:
    silence and stretches far under the loudest part are left out, so a tail or a gap does
    not water the number down. None when the input is silent throughout. -inf is
    reported as a very low number (JSON has no infinity)."""
    if x_in.size == 0 or x_in.shape != x_out.shape:
        return None
    block = max(1, js_round(LEVEL_BLOCK_MS / 1000.0 * sample_rate))
    p_in = _block_power(x_in, block)
    p_out = _block_power(x_out, block)
    loudest = float(np.max(p_in))
    gate = max(10 ** (LEVEL_ABS_GATE_DBFS / 10), loudest * 10 ** (-LEVEL_REL_GATE_DB / 10))
    active = p_in > gate
    if not active.any():
        return None
    ratio = float(p_out[active].sum()) / float(p_in[active].sum())
    return 10.0 * math.log10(max(ratio, 1e-30))


def mix_dry_wet(dry: Audio, wet: Audio, mix: float, latency_frames: int = 0) -> Audio:
    """`wet` blended with `dry` (mix 1 is all wet). The dry sound is delayed by
    `latency_frames` to line up with the wet one; the length is the wet one's."""
    mix = min(1.0, max(0.0, mix))
    if mix >= 1.0:
        return wet
    n = wet.shape[1]
    d = np.zeros_like(wet, dtype=np.float64)
    lag = max(0, latency_frames)
    if lag < n:
        take = min(n - lag, dry.shape[1])
        d[:, lag : lag + take] = dry[:, :take]
    return (wet.astype(np.float64) * mix + d * (1.0 - mix)).astype(np.float32)


def remove_dc(x: Audio) -> Audio:
    out = x.copy()
    for c in range(out.shape[0]):
        mean = float(np.mean(out[c], dtype=np.float64)) if out.shape[1] else 0.0
        if abs(mean) > 1e-6:
            out[c] = (out[c].astype(np.float64) - mean).astype(np.float32)
    return out


def utility(
    x: Audio,
    dc_remove: bool,
    invert_left: bool,
    invert_right: bool,
    swap: bool,
    width: float,
) -> Audio:
    """DC remove, polarity per channel, swap L/R, then stereo width (1 = as is, 0 = mono,
    2 = double the side). Channel 0 is "left" on a mono file; the rest needs two channels."""
    out = remove_dc(x) if dc_remove else x.copy()
    if invert_left and out.shape[0] >= 1:
        out[0] = -out[0]
    if out.shape[0] >= 2:
        if invert_right:
            out[1] = -out[1]
        if swap:
            out[[0, 1]] = out[[1, 0]]
        if abs(width - 1.0) > 1e-6:
            left = out[0].astype(np.float64)
            right = out[1].astype(np.float64)
            mid = (left + right) / 2
            side = (left - right) / 2 * width
            out[0] = (mid + side).astype(np.float32)
            out[1] = (mid - side).astype(np.float32)
    return out


def stereo_stats(x: Audio) -> tuple[float, float] | None:
    """Correlation of left and right (+1 mono, 0 unrelated, -1 out of phase) and the side / mid
    RMS ratio (0 mono, 1 as wide as it is deep); None for mono or silence."""
    if x.shape[0] < 2 or x.shape[1] == 0:
        return None
    left = x[0].astype(np.float64)
    right = x[1].astype(np.float64)
    energy = float(np.sqrt(np.sum(left * left) * np.sum(right * right)))
    mid = float(np.sqrt(np.mean(((left + right) / 2) ** 2)))
    side = float(np.sqrt(np.mean(((left - right) / 2) ** 2)))
    if energy <= 1e-12 or mid + side <= 1e-9:
        return None
    correlation = float(np.sum(left * right)) / energy
    return correlation, side / mid if mid > 1e-9 else 99.0


def reverse(x: Audio) -> Audio:
    return np.ascontiguousarray(x[:, ::-1])


# ----- Zero crossings -----


def snap_to_zero_crossing(
    channel: npt.NDArray[np.floating],
    position: float,
    max_deviation: int,
    edge: Literal["rising", "falling", "any"] = "rising",
) -> int:
    """The zero crossing nearest `position` within `max_deviation` frames (the first frame after
    the sign change; the earlier one on a tie), or `position` rounded when there is none."""
    length = len(channel)
    pos = max(1, min(js_round(position), length - 1))
    lo = max(1, pos - max_deviation)
    hi = min(length - 1, pos + max_deviation)
    if hi <= lo:
        return pos
    a = channel[lo:hi]
    b = channel[lo + 1 : hi + 1]
    rising = (a <= 0) & (b > 0)
    falling = (a >= 0) & (b < 0)
    hit = rising | falling if edge == "any" else rising if edge == "rising" else falling
    found = np.flatnonzero(hit) + lo + 1
    if found.size == 0:
        return pos
    return int(found[np.argmin(np.abs(found - pos))])


# ----- Fades -----


def fade_in_gain(curve: FadeCurve, t: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    if curve == "linear":
        return t
    if curve == "equal-power":
        return np.sin(t * math.pi / 2)
    return (1 - np.cos(t * math.pi)) / 2


def fade_out_gain(curve: FadeCurve, t: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    if curve == "linear":
        return 1 - t
    if curve == "equal-power":
        return np.cos(t * math.pi / 2)
    return (1 + np.cos(t * math.pi)) / 2


def fades(x: Audio, sample_rate: int, in_ms: float, out_ms: float, curve: FadeCurve) -> Audio:
    """Fade in from the start and out to the end; a fade of 0 or 1 sample does nothing."""
    out = x.copy()
    n = out.shape[1]
    n_in = min(n, max(0, ms_to_samples(in_ms, sample_rate)))
    if n_in > 1:
        t = (np.arange(n_in, dtype=np.float64) + 0.5) / n_in
        g = fade_in_gain(curve, t)
        out[:, :n_in] = (out[:, :n_in].astype(np.float64) * g).astype(np.float32)
    n_out = min(n, max(0, ms_to_samples(out_ms, sample_rate)))
    if n_out > 1:
        t = (np.arange(n_out, dtype=np.float64) + 0.5) / n_out
        g = fade_out_gain(curve, t)
        tail = out[:, n - n_out :].astype(np.float64) * g
        out[:, n - n_out :] = tail.astype(np.float32)
    return out


# ----- EQ: RBJ biquads, Butterworth cuts as cascades -----


@dataclass(frozen=True)
class Biquad:
    b0: float
    b1: float
    b2: float
    a1: float
    a2: float


def _norm(b0: float, b1: float, b2: float, a0: float, a1: float, a2: float) -> Biquad:
    return Biquad(b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def highpass(fc: float, sr: int, q: float = math.sqrt(0.5)) -> Biquad:
    w0 = 2 * math.pi * min(sr * 0.48, max(10.0, fc)) / sr
    cos = math.cos(w0)
    alpha = math.sin(w0) / (2 * q)
    return _norm((1 + cos) / 2, -(1 + cos), (1 + cos) / 2, 1 + alpha, -2 * cos, 1 - alpha)


def lowpass(fc: float, sr: int, q: float = math.sqrt(0.5)) -> Biquad:
    w0 = 2 * math.pi * min(sr * 0.49, max(20.0, fc)) / sr
    cos = math.cos(w0)
    alpha = math.sin(w0) / (2 * q)
    return _norm((1 - cos) / 2, 1 - cos, (1 - cos) / 2, 1 + alpha, -2 * cos, 1 - alpha)


def _tone_w0(fc: float, sr: int) -> float:
    return 2 * math.pi * min(sr * 0.45, max(20.0, fc)) / sr


def low_shelf(fc: float, db: float, q: float, sr: int) -> Biquad:
    a = 10 ** (db / 40)
    w0 = _tone_w0(fc, sr)
    cos = math.cos(w0)
    alpha = math.sin(w0) / (2 * max(0.1, q))
    k = 2 * math.sqrt(a) * alpha
    return _norm(
        a * (a + 1 - (a - 1) * cos + k),
        2 * a * (a - 1 - (a + 1) * cos),
        a * (a + 1 - (a - 1) * cos - k),
        a + 1 + (a - 1) * cos + k,
        -2 * (a - 1 + (a + 1) * cos),
        a + 1 + (a - 1) * cos - k,
    )


def high_shelf(fc: float, db: float, q: float, sr: int) -> Biquad:
    a = 10 ** (db / 40)
    w0 = _tone_w0(fc, sr)
    cos = math.cos(w0)
    alpha = math.sin(w0) / (2 * max(0.1, q))
    k = 2 * math.sqrt(a) * alpha
    return _norm(
        a * (a + 1 + (a - 1) * cos + k),
        -2 * a * (a - 1 + (a + 1) * cos),
        a * (a + 1 + (a - 1) * cos - k),
        a + 1 - (a - 1) * cos + k,
        2 * (a - 1 - (a + 1) * cos),
        a + 1 - (a - 1) * cos - k,
    )


def peaking(fc: float, db: float, q: float, sr: int) -> Biquad:
    a = 10 ** (db / 40)
    w0 = _tone_w0(fc, sr)
    cos = math.cos(w0)
    alpha = math.sin(w0) / (2 * max(0.1, q))
    return _norm(1 + alpha * a, -2 * cos, 1 - alpha * a, 1 + alpha / a, -2 * cos, 1 - alpha / a)


def butterworth_qs(slope_db: int) -> list[float]:
    """Section Qs of an N-th order Butterworth cut (N = slope / 6), as N/2 biquads."""
    order = slope_db // 6
    return [
        1 / (2 * math.sin(math.pi * (2 * k - 1) / (2 * order))) for k in range(1, order // 2 + 1)
    ]


def apply_biquads(x: Audio, stages: list[Biquad]) -> Audio:
    if not stages or x.shape[1] == 0:
        return x.copy()
    sos = np.array([[s.b0, s.b1, s.b2, 1.0, s.a1, s.a2] for s in stages], dtype=np.float64)
    y = signal.sosfilt(sos, x.astype(np.float64), axis=1)
    return np.ascontiguousarray(y, dtype=np.float32)


def response_db(stages: list[Biquad], hz: float, sr: int) -> float:
    """Magnitude response of a cascade at `hz`, as the client's EQ graph draws it."""
    if not stages:
        return 0.0
    w = 2 * math.pi * hz / sr
    c1, s1, c2, s2 = math.cos(w), math.sin(w), math.cos(2 * w), math.sin(2 * w)
    mag_sq = 1.0
    for s in stages:
        nr = s.b0 + s.b1 * c1 + s.b2 * c2
        ni = -(s.b1 * s1 + s.b2 * s2)
        dr = 1 + s.a1 * c1 + s.a2 * c2
        di = -(s.a1 * s1 + s.a2 * s2)
        mag_sq *= (nr * nr + ni * ni) / max(1e-12, dr * dr + di * di)
    return 10 * math.log10(max(1e-6, mag_sq))


# ----- Clipper: threshold relative to the peak, tanh knee (0 = hard), 4x oversampled -----

CLIP_MAX_REDUCTION_DB = 12.0
_OS = 4
_TAPS = 129
_BETA = 8.0
_HALF = (_TAPS - 1) // 2
_P = _HALF // _OS
_CONTEXT = math.ceil(_HALF / _OS) + 1
_MARGIN = _CONTEXT + 8
_fir_cache: npt.NDArray[np.float32] | None = None


def _bessel_i0(x: float) -> float:
    total = 1.0
    term = 1.0
    for k in range(1, 40):
        term *= (x / (2 * k)) * (x / (2 * k))
        total += term
        if term < 1e-12 * total:
            break
    return total


def _fir() -> npt.NDArray[np.float32]:
    """Kaiser-windowed sinc low-pass at the base rate's Nyquist, rounded as the client does."""
    global _fir_cache
    if _fir_cache is not None:
        return _fir_cache
    fc = 0.5 / _OS
    i0b = _bessel_i0(_BETA)
    h = np.empty(_TAPS, dtype=np.float32)
    for n in range(_TAPS):
        m = n - _HALF
        sinc = 2 * fc if m == 0 else math.sin(2 * math.pi * fc * m) / (math.pi * m)
        r = m / _HALF
        h[n] = sinc * _bessel_i0(_BETA * math.sqrt(max(0.0, 1 - r * r))) / i0b
    total = float(np.sum(h, dtype=np.float64))
    _fir_cache = (h.astype(np.float64) / total).astype(np.float32)
    return _fir_cache


def knee_start(t: float, knee: float) -> float:
    return t * (1 - 0.6 * max(0.0, min(1.0, knee)))


def clip_threshold(peak: float, reduction_db: float) -> float | None:
    if reduction_db <= 0.01 or peak <= 1e-6:
        return None
    return peak * 10 ** (-min(CLIP_MAX_REDUCTION_DB, reduction_db) / 20)


def clip_curve(x: npt.NDArray[np.float64], t: float, k: float) -> npt.NDArray[np.float64]:
    a = np.abs(x)
    span = t - k
    if span > 1e-12:
        bent = k + span * np.tanh((a - k) / span)
    else:
        bent = np.full_like(a, t)
    return np.where(a <= k, x, np.copysign(bent, x))


def _active_ranges(x: Audio, k: float) -> list[tuple[int, int]]:
    """Stretches where any channel exceeds `k`, padded by the filter margin and merged."""
    n = x.shape[1]
    hot = np.flatnonzero(np.any(np.abs(x) > k, axis=0))
    if hot.size == 0:
        return []
    breaks = np.flatnonzero(np.diff(hot) > 2 * _MARGIN + 1)
    firsts = np.concatenate(([hot[0]], hot[breaks + 1]))
    lasts = np.concatenate((hot[breaks], [hot[-1]]))
    return [
        (max(0, int(f) - _MARGIN), min(n, int(last) + 1 + _MARGIN))
        for f, last in zip(firsts, lasts, strict=True)
    ]


def _clip_stretch(src: npt.NDArray[np.float32], a: int, b: int, t: float, k: float) -> Audio:
    """Oversample `src[a:b]` (with filter context), clip, and return the input plus the
    band-limited change the clip made. Only the change goes through the down-filter, so a
    sample that no clip reaches comes back exactly as it went in (a silent delta, ADR 0034):
    filtering the whole stretch would leave the filters' round-trip error in it."""
    h = _fir().astype(np.float64)
    u0 = a - _CONTEXT
    u1 = b + _CONTEXT
    n = u1 - u0
    xs = np.zeros(n + 2 * _P + 1, dtype=np.float64)
    lo = u0 - _P
    s0, s1 = max(0, lo), min(src.shape[0], lo + xs.shape[0])
    if s1 > s0:
        xs[s0 - lo : s1 - lo] = src[s0:s1]
    full = signal.upfirdn(h, xs, up=_OS)
    up = (full[2 * _HALF : 2 * _HALF + n * _OS] * _OS).astype(np.float32)
    up64 = up.astype(np.float64)
    change = clip_curve(up64, t, k).astype(np.float32).astype(np.float64) - up64
    down = signal.upfirdn(h, change, down=_OS)
    first = _CONTEXT + _HALF // _OS
    return (src[a:b].astype(np.float64) + down[first : first + (b - a)]).astype(np.float32)


def clip_peaks(
    x: Audio, reduction_db: float, knee: float, oversample: bool
) -> tuple[Audio, float | None]:
    """Clip relative to the input's peak. Returns the audio and the threshold, or None when
    nothing reached the knee (the audio is then unchanged)."""
    t = clip_threshold(peak_of(x), reduction_db)
    if t is None:
        return x.copy(), None
    k = knee_start(t, knee)
    ranges = _active_ranges(x, k)
    if not ranges:
        return x.copy(), None
    out = x.copy()
    for c in range(out.shape[0]):
        for a, b in ranges:
            if oversample:
                out[c, a:b] = _clip_stretch(x[c], a, b, t, k)
            else:
                seg = clip_curve(x[c, a:b].astype(np.float64), t, k)
                out[c, a:b] = seg.astype(np.float32)
    return out, t
