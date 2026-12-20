"""The hit finder for the `hits` command (ADR 0038): where each hit in a take starts and ends.

One detector on the level curve `envelope` uses (`analysis.level_curve`), so the two agree. A
hit is a peak of that curve that rises at least `PROMINENCE_DB` above the quietest point since
the hit before it (the first: above the sound's floor), or jumps `JUMP_DB` on a ring that is
falling; peaks closer than the minimum gap keep the louder. Its start is found on the
samples and moved back to a zero crossing; its end is where the level stays `TAIL_DROP_DB` below
its peak, or the next hit's start. Pure functions of planar float32 audio and its rate.

Tunables are the module constants below.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from scipy.ndimage import uniform_filter1d
from scipy.signal import find_peaks

from .analysis import (
    ATTACK_HIGH_SHARE,
    ATTACK_LOW_SHARE,
    ENVELOPE_HOP_S,
    ENVELOPE_WINDOW_S,
    TAIL_DROP_DB,
    Audio,
    level_curve,
)

#: A peak of the level curve must rise this far (dB) above the quietest point between it and
#: the hit before to count as a hit of its own: lower finds softer re-hits and bounces, higher
#: keeps only clear hits.
PROMINENCE_DB = 8.0
#: Or a peak that jumps this far (dB) within JUMP_WINDOW_S, once the level has fallen FALL_DB
#: since the hit before: a hit on a ring that has not died away (a swell never falls). Lower
#: finds softer re-hits, higher only clear ones.
JUMP_DB = 6.0
JUMP_WINDOW_S = 0.03
FALL_DB = 3.0
#: Both rises are judged on the level averaged over this long, so the ripple of a low tone in the
#: 5 ms curve is not a rise; the times still come from the 5 ms curve.
RISE_WINDOW_S = 0.02
#: Hits more than this far (dB) under the loudest are left out: bleed, room tone, a far step.
RANGE_DB = 40.0
#: Nothing quieter than this (dBFS, level curve) is a hit.
MIN_LEVEL_DBFS = -60.0
#: The start is the first sample over this far (dB) under the hit's peak sample, searched back
#: from the peak to the quietest point before it.
START_DROP_DB = 30.0
#: The sound's floor: this percentile of its level curve (its quietest stretches; silence
#: either side counts). The first hit must rise PROMINENCE_DB above it, so a noise floor, hum
#: or a held tone is not a hit.
FLOOR_PERCENTILE = 10.0
#: A hit's start must pass the loudest sample of the BACKGROUND_SPAN_S before its valley times
#: this: a noise floor, or the hit before still ringing, is not the new hit's start.
BACKGROUND_MARGIN = 1.5
BACKGROUND_SPAN_S = 0.01
#: How far (ms) a start may move back, and an end either way, to land on a zero crossing.
SNAP_MS = 2.0


@dataclass(frozen=True)
class Hit:
    start_s: float
    peak_s: float
    end_s: float
    peak_dbfs: float
    attack_s: float
    tail_s: float
    tail_cut: bool


@dataclass(frozen=True)
class Hits:
    count: int
    hits: list[Hit]


def _db(level: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    with np.errstate(divide="ignore"):
        return np.maximum(20.0 * np.log10(level), -200.0)


def _zero_back(mono: npt.NDArray[np.float32], frame: int, reach: int) -> int:
    """The last zero crossing at or before `frame` within `reach` frames (the frame after the
    sign change), or `frame` when there is none."""
    lo = max(1, frame - reach)
    if frame <= lo:
        return frame
    a, b = mono[lo - 1 : frame], mono[lo : frame + 1]
    found = np.flatnonzero((a <= 0) != (b <= 0)) + lo
    return int(found[-1]) if found.size else frame


def _zero_near(mono: npt.NDArray[np.float32], frame: int, reach: int, limit: int) -> int:
    """The zero crossing nearest `frame` within `reach` frames and not after `limit`."""
    lo, hi = max(1, frame - reach), min(limit, frame + reach, mono.shape[0] - 1)
    if hi <= lo:
        return min(frame, limit)
    a, b = mono[lo - 1 : hi], mono[lo : hi + 1]
    found = np.flatnonzero((a <= 0) != (b <= 0)) + lo
    if found.size == 0:
        return min(frame, limit)
    return int(found[np.argmin(np.abs(found - frame))])


def find_hits(
    audio: Audio,
    sr: int,
    min_gap_s: float,
    max_hits: int,
) -> Hits:
    """The hits of `audio` in time order, at least `min_gap_s` apart: the loudest `max_hits`
    of them (still in time order); `count` is how many were found. Times are seconds from the start of
    `audio`; `start_s` and `end_s` are cut points on zero crossings."""
    frames = int(audio.shape[1])
    if frames == 0 or audio.shape[0] == 0:
        return Hits(count=0, hits=[])
    level, hop = level_curve(audio, sr)
    db = _db(level)
    loudest = float(np.max(db))
    if loudest < MIN_LEVEL_DBFS:
        return Hits(count=0, hits=[])
    hop_s = hop / sr
    gap = max(1, round(min_gap_s / hop_s))
    # Pad with silence so a hit at the very start or end has a valley to rise from.
    padded = np.concatenate(([-200.0], db, [-200.0]))
    cands, _ = find_peaks(padded, distance=gap, height=max(MIN_LEVEL_DBFS, loudest - RANGE_DB))
    # A hit rises PROMINENCE_DB above the quietest point since the hit before (only the left
    # side counts: the next hit may come before this one has died away). A higher peak that
    # does not is the same hit still rising, so it takes the place of the one before.
    width = max(1, round(RISE_WINDOW_S / hop_s))
    power = np.maximum(uniform_filter1d(level * level, size=width, mode="nearest"), 0.0)
    smooth = _db(np.sqrt(power))
    floor_db = float(np.percentile(np.concatenate(([-200.0], smooth, [-200.0])), FLOOR_PERCENTILE))
    reach_rise = width // 2 + 1
    jump_hops = max(1, round(JUMP_WINDOW_S / hop_s))
    kept: list[int] = []
    tops: list[float] = []
    for c in cands - 1:
        top = float(np.max(smooth[max(0, c - reach_rise) : c + reach_rise + 1]))
        if kept:
            valley = float(np.min(smooth[kept[-1] + 1 : c + 1]))
        else:
            # The first rises from the floor, or from whatever is quieter before it.
            valley = min(float(np.min(smooth[: c + 1])), floor_db)
        jumped = False
        if kept:
            # Only on a ring that has been falling: a swell still rising is the same hit.
            before = float(smooth[max(c - jump_hops, kept[-1])])
            fell = tops[-1] - valley >= FALL_DB
            jumped = fell and top - before >= JUMP_DB
        if top - valley >= PROMINENCE_DB or jumped:
            kept.append(int(c))
            tops.append(top)
        elif kept and db[c] > db[kept[-1]]:
            kept[-1] = int(c)
            tops[-1] = max(tops[-1], top)
    # Every hit is placed before any is dropped: a hit's start and end depend on its
    # neighbours, also the ones `max_hits` leaves out.
    peaks = np.asarray(kept, dtype=np.int64)
    count = int(peaks.size)

    mono = audio.mean(axis=0) if audio.shape[0] > 1 else audio[0]
    mag = np.abs(audio).max(axis=0)
    reach = max(1, round(sr * SNAP_MS / 1000.0))
    tail_ratio = 10.0 ** (-TAIL_DROP_DB / 20.0)
    margin = round(ENVELOPE_WINDOW_S / ENVELOPE_HOP_S) // 2 + 1
    starts: list[int] = []
    out: list[Hit] = []
    # Valleys: the quietest hop between consecutive hits bounds each hit's start search.
    for n, p in enumerate(peaks):
        prev = int(peaks[n - 1]) if n else -1
        low = prev + 1 + int(np.argmin(db[prev + 1 : p + 1])) if p > prev + 1 else max(0, int(p))
        lo_frame = low * hop
        hi_frame = min(frames, (p + 1) * hop)
        seg = mag[lo_frame:hi_frame]
        peak_frame = lo_frame + int(np.argmax(seg)) if seg.size else p * hop
        # The start: the first sample on the way up over START_DROP_DB under the peak sample,
        # and over what was already sounding at the valley (noise, or the hit before ringing).
        span = max(hop, round(sr * BACKGROUND_SPAN_S))
        behind = mag[max(0, lo_frame + hop - span) : lo_frame + hop] if lo_frame else mag[:0]
        background = float(np.max(behind)) * BACKGROUND_MARGIN if behind.size else 0.0
        thr = max(mag[peak_frame] * 10.0 ** (-START_DROP_DB / 20.0), background)
        rise = mag[lo_frame : peak_frame + 1]
        over = np.flatnonzero(rise >= thr)
        first = lo_frame + int(over[0]) if over.size else peak_frame
        starts.append(_zero_back(mono, first, reach))
    for n, p in enumerate(peaks):
        nxt_start = starts[n + 1] if n + 1 < len(starts) else frames
        # Up to half a window before the hop the next hit starts in: the centred window sees
        # its attack that early, and its attack is not this tail.
        nxt_hop = min(level.shape[0], max(p + 1, nxt_start // hop - margin))
        after = level[p:nxt_hop]
        above = np.flatnonzero(after >= level[p] * tail_ratio)
        last_hop = p + int(above[-1]) if above.size else p
        tail_cut = last_hop + 1 >= nxt_hop and (nxt_hop < level.shape[0] or nxt_start >= frames)
        end = nxt_start if tail_cut else min(nxt_start, (last_hop + 1) * hop)
        if not tail_cut:
            end = _zero_near(mono, end, reach, nxt_start)
        start = starts[n]
        lo_frame = start
        seg = mag[lo_frame : max(lo_frame + 1, min(end, (p + 1) * hop))]
        peak_frame = lo_frame + int(np.argmax(seg)) if seg.size else start
        rise = level[max(0, start // hop) : p + 1]
        low_i = int(np.argmax(rise >= ATTACK_LOW_SHARE * level[p])) if rise.size else 0
        high_i = int(np.argmax(rise >= ATTACK_HIGH_SHARE * level[p])) if rise.size else 0
        peak_amp = float(mag[peak_frame]) if frames else 0.0
        out.append(
            Hit(
                start_s=round(start / sr, 6),
                peak_s=round(peak_frame / sr, 6),
                end_s=round(float(end) / sr, 6),
                peak_dbfs=round(20.0 * math.log10(peak_amp), 2) if peak_amp > 0 else -120.0,
                attack_s=round((high_i - low_i) * hop_s, 4),
                tail_s=round(max(0.0, end / sr - float(p + 0.5) * hop_s), 4),
                tail_cut=bool(tail_cut),
            )
        )
    if count > max_hits:
        loudest_first = sorted(range(count), key=lambda i: out[i].peak_dbfs, reverse=True)
        out = [out[i] for i in sorted(loudest_first[:max_hits])]
    return Hits(count=count, hits=out)
