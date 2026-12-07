"""Loop candidate search: where a sound can loop, and how long the loop should be (ADR 0030).

The one implementation of loop search; the Studio asks for it over /api/fx/loop-candidates.

Coarse stage, on band energies (dB in log-spaced bands, per hop):

- **Join cost** of a loop [s, e): how far the audio around the wrap differs from the audio it
  stands in for. After the wrap the listener hears what follows s where what follows e belongs,
  and before it what precedes e where what precedes s belongs, so the cost compares the frames
  around s with those around e, `context` frames on each side (one side at the file's edges).
  Only joins in sounding audio count.
- **Repetition** per lag: the mean-centred band energies correlated over one whole period. A lag
  whose period matches the next one throughout, clearly above the lags around it, means the
  source repeats; its fundamental is the first suggestion.

Without repetition the length is a preference, so the suggestions spread over length ranges, each
the cleanest join in its range, led by the longest loop that still joins cleanly.

Fine stage: each suggestion's movable end is aligned by waveform correlation, first on a
low-passed, decimated signal over the coarse hop, then sample by sample. Zero-crossing snapping is
left to the Studio, which applies its own snap setting when a suggestion is chosen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from scipy import fft as sp_fft
from scipy.signal import lfilter

Mode = Literal["pairs", "fixed_end"]
FloatArray = NDArray[np.float64]

#: Finest and target coarse resolution: hops grow on long searches so the lag scan stays bounded.
MIN_HOP_S = 0.02
#: Bound on frames x lags in the coarse scan (time and memory scale with it).
SCAN_BUDGET = 2_000_000
BANDS = 24
LOWEST_BAND_HZ = 40.0
#: Band levels below the loudest frame's level minus this are floored (digital silence).
FLOOR_DB = 80.0
#: A frame sounds when its level is within this of the file's 95th-percentile level.
ACTIVE_RANGE_DB = 40.0
#: Share of a join's context that must sound.
JOIN_ACTIVE_SHARE = 0.9
#: Without repetition, a file sounding in less than this share of its frames gets no suggestions
#: (one-shots padded with silence).
MIN_ACTIVE_SHARE = 0.6
#: Repetition: correlation over a whole period, its lead over the lags around it, and the share of
#: the period that must sound in both copies.
REPEAT_MIN = 0.8
REPEAT_PROMINENCE = 0.25
REPEAT_ACTIVE_SHARE = 0.5
#: Frames the band levels are smoothed over before repetition is measured.
REPEAT_SMOOTH = 5
#: Shortest lag judged for repetition, in frames: below it, smoothing and block overlap alone
#: make neighbouring frames correlate.
REPEAT_MIN_LAG_FRAMES = 4 * REPEAT_SMOOTH
#: A whole fraction of the strongest repetition is its fundamental when it repeats nearly as
#: strongly (within this); weaker sub-rhythms inside the period are not.
REPEAT_FUNDAMENTAL_SLACK = 0.1
#: "Joins cleanly": a join cost within this share of the frame noise (see _frame_noise) of the
#: cleanest join in the file.
CLEAN_SLACK = 0.15
#: Fine stage: low-pass corner and decimation of the alignment signal, its window cap, the
#: smallest search radius, and the sample-level window.
ALIGN_LOWPASS_HZ = 1000.0
DECIMATE = 8
ALIGN_WINDOW_MAX_MS = 300.0
ALIGN_RADIUS_MIN_MS = 150.0
SAMPLE_WINDOW_MS = 20.0
#: Suggestions whose length is within this of an earlier one's are dropped (near-duplicates).
SEPARATION_S = 0.3


@dataclass(frozen=True)
class LoopCandidate:
    start: int
    end: int
    #: Join quality in [0, 1]: 1 is a join indistinguishable from the source, 0 is no better than
    #: a cut at a random place.
    score: float
    #: True when the length is the source's own repetition period.
    period: bool


@dataclass(frozen=True)
class LoopSearch:
    candidates: list[LoopCandidate]
    #: Why the list is empty, for the user; None when there are candidates.
    reason: str | None = None


@dataclass(frozen=True)
class _Features:
    hop: int  # samples per frame
    bands: FloatArray  # frames x bands, dB
    active: NDArray[np.bool_]


def mono_mix(audio: NDArray[np.floating]) -> NDArray[np.float32]:
    """Planar (channels, frames) audio as one channel."""
    a = np.asarray(audio)
    mono = a[0].astype(np.float32) if a.shape[0] == 1 else a.mean(axis=0, dtype=np.float32)
    return np.nan_to_num(mono, nan=0.0, posinf=0.0, neginf=0.0)


def _hop_samples(frames: int, sample_rate: int, max_lag_s: float) -> int:
    dur = frames / sample_rate
    hop_s = max(MIN_HOP_S, math.sqrt(dur * max(max_lag_s, MIN_HOP_S) / SCAN_BUDGET))
    return max(16, int(round(hop_s * sample_rate)))


def _features(mono: NDArray[np.float32], sample_rate: int, hop: int) -> _Features:
    """Band levels per hop: power spectra of overlapping blocks, averaged per hop. Overlap keeps
    the levels steady when the same audio sits a fraction of a hop apart; long hops average
    several blocks and need less of it."""
    sub = 1 << max(7, min(10, int(math.floor(math.log2(max(hop, 128))))))
    per_hop = max(1, hop // sub)
    block = (4 if per_hop < 4 else 2) * sub
    hop = sub * per_hop
    frames = len(mono) // hop
    if frames == 0:
        return _Features(hop, np.zeros((0, 1)), np.zeros(0, dtype=bool))
    padded = np.concatenate([mono, np.zeros(block, dtype=np.float32)])
    lo = max(1, int(LOWEST_BAND_HZ * block / sample_rate))
    edges = np.unique(np.geomspace(lo, block // 2, BANDS + 1).astype(int))
    window = np.hanning(block).astype(np.float32)
    out = np.empty((frames, len(edges) - 1))
    step = max(1, 4096 // per_hop)  # frames per chunk, to bound memory
    for f0 in range(0, frames, step):
        f1 = min(frames, f0 + step)
        seg = padded[f0 * hop : f1 * hop + block]
        blocks = np.lib.stride_tricks.sliding_window_view(seg, block)[::sub][: (f1 - f0) * per_hop]
        spec = sp_fft.rfft(blocks * window, axis=1, workers=-1)
        power = (spec.real**2 + spec.imag**2).astype(np.float64)
        csum = np.cumsum(power, axis=1)
        band = csum[:, edges[1:] - 1] - csum[:, edges[:-1] - 1]
        out[f0:f1] = band.reshape(f1 - f0, per_hop, -1).mean(axis=1)
    db = 10.0 * np.log10(out + 1e-12)
    total = 10.0 * np.log10(out.sum(axis=1) + 1e-12)
    db = np.maximum(db, float(np.max(db)) - FLOOR_DB)
    active = total >= np.percentile(total, 95) - ACTIVE_RANGE_DB
    return _Features(hop, db, active)


def _window_sum(x: FloatArray, lo: NDArray[np.int64], hi: NDArray[np.int64]) -> FloatArray:
    """sum(x[lo:hi]) per row of lo/hi, via a cumulative sum."""
    c = np.concatenate(([0.0], np.cumsum(x)))
    return np.asarray(c[hi] - c[lo])


@dataclass(frozen=True)
class _Scan:
    lags: NDArray[np.int64]
    cost: FloatArray  # best join cost per lag (inf: no valid join)
    start: NDArray[np.int64]  # the start frame of that join
    repeat: FloatArray  # repetition per lag (-1: not measurable)


def _scan(
    f: _Features,
    min_lag: int,
    max_lag: int,
    context: int,
    fixed_end: int | None,
) -> _Scan:
    """Per lag: the cleanest join (over all starts, or the one start a fixed end allows) and the
    source's repetition at that lag."""
    bands, active = f.bands, f.active.astype(np.float64)
    n = len(bands)
    z = bands - bands[f.active].mean(axis=0) if f.active.any() else bands - bands.mean(axis=0)
    z = z / (z[f.active].std(axis=0) + 1e-6 if f.active.any() else z.std(axis=0) + 1e-6)
    # Repetition is judged on levels smoothed over a few frames, so the same audio a fraction of
    # a hop apart still correlates.
    kernel = np.ones(REPEAT_SMOOTH) / REPEAT_SMOOTH
    z = np.apply_along_axis(lambda col: np.convolve(col, kernel, mode="same"), 0, z)
    z = z / (np.linalg.norm(z, axis=1, keepdims=True) + 1e-9)

    lags = np.arange(min_lag, max_lag + 1, dtype=np.int64)
    cost = np.full(len(lags), np.inf)
    start = np.zeros(len(lags), dtype=np.int64)
    repeat = np.full(len(lags), -1.0)
    for k, lag in enumerate(lags):
        m = n - int(lag)  # frames t with both t and t + lag inside the file
        if m <= 0:
            continue
        d = np.abs(bands[:m] - bands[lag:]).mean(axis=1)
        both = active[:m] * active[lag:]
        if fixed_end is None:
            s = np.arange(0, m + 1, dtype=np.int64)
        else:
            s = np.array([fixed_end - lag], dtype=np.int64)
            if s[0] < 0 or s[0] > m:
                continue
        lo = np.maximum(s - context, 0)
        hi = np.minimum(s + context, m)
        count = (hi - lo).astype(np.float64)
        ok = count >= context
        with np.errstate(invalid="ignore", divide="ignore"):
            c = _window_sum(d, lo, hi) / count
            sounding = _window_sum(both, lo, hi) / count
        ok &= sounding >= JOIN_ACTIVE_SHARE
        if ok.any():
            valid = np.where(ok, c, np.inf)
            j = int(np.argmin(valid))
            cost[k], start[k] = valid[j], s[j]
        # Repetition over one whole period: needs two full copies.
        if m >= lag:
            r = np.einsum("ij,ij->i", z[:m], z[lag:]) * both
            starts = np.arange(0, m - int(lag) + 1, dtype=np.int64)
            ends = starts + lag
            cover = _window_sum(both, starts, ends)
            good = cover >= REPEAT_ACTIVE_SHARE * float(lag)
            if good.any():
                mean_r = _window_sum(r, starts, ends) / np.maximum(cover, 1.0)
                repeat[k] = float(np.where(good, mean_r, -1.0).max())
    return _Scan(lags, cost, start, repeat)


def _period(scan: _Scan) -> int | None:
    """Index into scan.lags of the source's repetition period, or None."""
    rep = scan.repeat
    if not (rep > -1).any():
        return None
    nl = len(rep)
    base = np.array([np.median(rep[int(i * 0.67) : max(int(i * 1.5), i + 2)]) for i in range(nl)])
    strong = (
        np.isfinite(scan.cost)
        & (rep >= REPEAT_MIN)
        & (rep - base >= REPEAT_PROMINENCE)
        & (scan.lags >= REPEAT_MIN_LAG_FRAMES)
    )
    if not strong.any():
        return None
    # The strongest repetition, then its fundamental: a whole fraction of it that repeats too.
    peak = int(np.argmax(np.where(strong, rep, -np.inf)))
    tol = 2  # frames
    for div in range(int(scan.lags[peak] // scan.lags[0]), 1, -1):
        target = scan.lags[peak] / div
        near = np.where(
            strong
            & (np.abs(scan.lags - target) <= tol)
            & (rep >= rep[peak] - REPEAT_FUNDAMENTAL_SLACK)
        )[0]
        if len(near):
            peak = int(near[np.argmax(rep[near])])
            break
    return peak


def _frame_noise(f: _Features, context: int) -> float:
    """The sound's own change from one frame to the next, as a join cost. A join that differs
    from the source no more than the source differs from itself a frame later is perfect; the
    score falls off with what a join costs beyond this."""
    lag = 1
    if len(f.bands) <= lag + 2 * context:
        return 1e-6
    both = (f.active[:-lag] & f.active[lag:]).astype(np.float64)
    d = np.abs(f.bands[:-lag] - f.bands[lag:]).mean(axis=1)
    box = np.ones(2 * context) / (2 * context)
    dc, bc = np.convolve(d, box, "valid"), np.convolve(both, box, "valid")
    ok = bc >= JOIN_ACTIVE_SHARE
    return max(float(np.median(dc[ok])), 1e-6) if ok.any() else 1e-6


def _ranges(lo: int, hi: int, count: int) -> list[tuple[int, int]]:
    """`count` length ranges between lo and hi, log-spaced (short, medium, long)."""
    if hi <= lo:
        return [(lo, hi)]
    edges = np.unique(np.round(np.geomspace(lo, hi + 1, count + 1)).astype(int))
    return [(int(a), int(b) - 1) for a, b in zip(edges[:-1], edges[1:], strict=True) if b - 1 >= a]


def _best_match(x: FloatArray, lo: int, ref: FloatArray) -> tuple[int, float]:
    """The offset j whose window x[j:j+len(ref)] best matches `ref` (normalized correlation,
    mean removed), as lo + j, and its correlation; (-1, -1) when nothing fits."""
    w = len(ref)
    if w < 2 or len(x) < w:
        return -1, -1.0
    r = ref - ref.mean()
    win = np.lib.stride_tricks.sliding_window_view(x, w)
    wc = win - win.mean(axis=1, keepdims=True)
    c = (wc @ r) / (np.sqrt((wc * wc).sum(axis=1) * float(r @ r)) + 1e-12)
    j = int(np.argmax(c))
    return lo + j, float(c[j])


def _lowpassed(mono: NDArray[np.float32], sample_rate: int, lo: int, hi: int) -> FloatArray:
    """The alignment signal for decimated indices [lo, hi): low-passed, then averaged per
    DECIMATE samples. Filtered locally, with a short run-in so the filter has settled."""
    lo, hi = max(0, lo), max(0, min(hi, len(mono) // DECIMATE))
    if hi <= lo:
        return np.zeros(0)
    run_in = min(lo * DECIMATE, int(0.01 * sample_rate))
    seg = mono[lo * DECIMATE - run_in : hi * DECIMATE].astype(np.float64)
    k = math.exp(-2 * math.pi * ALIGN_LOWPASS_HZ / sample_rate)
    y = np.asarray(lfilter([1 - k], [1, -k], seg))[run_in:]
    return y.reshape(-1, DECIMATE).mean(axis=1)


def _align(
    mono: NDArray[np.float32],
    sample_rate: int,
    fixed: int,
    moving: int,
    radius: int,
    window_ms: float,
    lo_limit: int,
    hi_limit: int,
) -> int:
    """Move `moving` (within [lo_limit, hi_limit]) so the audio at it lines up with the audio at
    `fixed`. The run-up before each point is compared, or what follows them where there is none.
    First on the low-passed, decimated signal over `radius`, then sample by sample."""
    w = max(8, int(min(window_ms, ALIGN_WINDOW_MAX_MS) * sample_rate / 1000 / DECIMATE))
    before = min(fixed, moving - radius) >= w * DECIMATE
    off = -w if before else 0
    fd, md, rd = fixed // DECIMATE, moving // DECIMATE, radius // DECIMATE + 1
    lo = max(lo_limit // DECIMATE, md - rd) + off
    hi = min(hi_limit // DECIMATE, md + rd) + off
    ref = _lowpassed(mono, sample_rate, fd + off, fd + off + w)
    if hi < lo or len(ref) < w:
        return moving
    p, _ = _best_match(_lowpassed(mono, sample_rate, lo, hi + w), max(lo, 0), ref)
    if p < 0:
        return moving
    coarse = (p - off) * DECIMATE + (moving - md * DECIMATE)
    ws = max(8, int(SAMPLE_WINDOW_MS * sample_rate / 1000))
    soff = -ws if before else 0
    lo = max(0, max(lo_limit, coarse - 2 * DECIMATE) + soff)
    hi = min(len(mono) - ws, min(hi_limit, coarse + 2 * DECIMATE) + soff)
    if fixed + soff < 0 or fixed + soff + ws > len(mono) or hi < lo:
        return coarse
    ref_s = mono[fixed + soff : fixed + soff + ws].astype(np.float64)
    p, _ = _best_match(mono[lo : hi + ws].astype(np.float64), lo, ref_s)
    return coarse if p < 0 else p - soff


def find_loop_candidates(
    audio: NDArray[np.floating],
    sample_rate: int,
    *,
    mode: Mode = "pairs",
    loop_end: int | None = None,
    min_length: int,
    max_length_s: float = 60.0,
    window_ms: float = 400.0,
    count: int = 8,
) -> LoopSearch:
    """Loop suggestions for planar `audio`, best first.

    `pairs` places start and end freely; `fixed_end` keeps `loop_end` and finds starts.
    `max_length_s` caps the suggested length; -1 lifts the cap (the whole sound may then loop).
    """
    mono = mono_mix(audio)
    total = len(mono)
    if mono.size == 0 or float(np.max(np.abs(mono))) <= 1e-6:
        return LoopSearch([], "The sound is silent.")
    # Guard against near-silent tracks whose relative 95th percentile would still pass active_range.
    frame_size = int(sample_rate * 0.02)
    if frame_size > 0 and len(mono) >= frame_size:
        num_frames = len(mono) // frame_size
        frames_reshaped = mono[: num_frames * frame_size].reshape(num_frames, frame_size)
        frame_rms = np.sqrt(np.mean(frames_reshaped**2, axis=1) + 1e-12)
        frame_db = 20.0 * np.log10(frame_rms)
        if float(np.percentile(frame_db, 95)) <= -110.0:
            return LoopSearch([], "The sound is silent.")
    elif float(20.0 * np.log10(np.sqrt(np.mean(mono**2) + 1e-12))) <= -110.0:
        return LoopSearch([], "The sound is silent.")

    end_fixed = (
        None
        if mode == "pairs"
        else max(0, min(total if loop_end is None else int(loop_end), total))
    )
    span = total if end_fixed is None else end_fixed
    max_len = span if max_length_s < 0 else min(span, int(max_length_s * sample_rate))
    min_len = max(2, int(min_length))
    if max_len < min_len or total < 2:
        return LoopSearch([], "The sound is shorter than the minimum loop length.")

    hop = _hop_samples(total, sample_rate, max_len / sample_rate)
    f = _features(mono, sample_rate, hop)
    hop = f.hop
    n = len(f.bands)
    context = max(2, int(round(window_ms / 1000 * sample_rate / hop)))
    min_lag = max(1, int(math.ceil(min_len / hop)))
    max_lag = min(max_len // hop, n - context)
    if n < 2 * context or max_lag < min_lag:
        return LoopSearch([], "The sound is too short for this minimum loop length.")
    fixed_frame = None if end_fixed is None else min(n, int(round(end_fixed / hop)))
    scan = _scan(f, min_lag, max_lag, context, fixed_frame)
    if not np.isfinite(scan.cost).any():
        return LoopSearch([], "No place where the sound can loop cleanly.")

    period = _period(scan)
    noise = _frame_noise(f, context)
    if period is None and float(f.active.mean()) < MIN_ACTIVE_SHARE:
        return LoopSearch([], "Too little of the sound is audible to loop it.")

    picks: list[tuple[int, bool]] = []  # (index into scan.lags, is the period)
    if period is not None:
        picks.append((period, True))
    finite = np.isfinite(scan.cost)
    best = float(np.min(scan.cost[finite]))
    clean = np.where(finite & (scan.cost <= best + CLEAN_SLACK * noise))[0]
    picks.append((int(clean[-1]), False))
    per_range: list[int] = []
    for lo, hi in _ranges(min_lag, max_lag, count):
        idx = np.where(finite & (scan.lags >= lo) & (scan.lags <= hi))[0]
        if len(idx):
            per_range.append(int(idx[np.argmin(scan.cost[idx])]))
    picks += [(i, False) for i in sorted(per_range, key=lambda i: float(scan.cost[i]))]

    radius = max(hop, int(ALIGN_RADIUS_MIN_MS * sample_rate / 1000))
    sep = int(SEPARATION_S * sample_rate)

    out: list[LoopCandidate] = []
    seen: set[int] = set()
    for i, is_period in picks:
        if i in seen:
            continue
        seen.add(i)
        lag = int(scan.lags[i])
        s = int(scan.start[i]) * hop
        if end_fixed is None:
            e = s + lag * hop
            if e >= total - hop:
                e = total  # a join at the file's end: keep the end, align the start
            if e == total:
                s = _align(
                    mono, sample_rate, e, s, radius, window_ms, max(0, e - max_len), e - min_len
                )
            else:
                e = _align(
                    mono, sample_rate, s, e, radius, window_ms, s + min_len, min(total, s + max_len)
                )
        else:
            e = end_fixed
            s = _align(mono, sample_rate, e, s, radius, window_ms, max(0, e - max_len), e - min_len)
        s, e = max(0, s), min(total, e)
        if e - s < min_len or e - s > max_len:
            continue
        if any(abs((c.end - c.start) - (e - s)) <= sep for c in out):
            continue
        score = math.exp(-max(0.0, float(scan.cost[i]) - noise) / noise)
        out.append(LoopCandidate(s, e, score, is_period))
        if len(out) >= count:
            break
    return LoopSearch(out, None if out else "No place where the sound can loop cleanly.")
