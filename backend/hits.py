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
#: A hit's start must pass the loudest sample of the bed times BACKGROUND_MARGIN: the bed is
#: the BACKGROUND_SPAN_S before the averaged level starts to rise RISE_START_DB over its
#: valley, so a noise floor, hum, DC offset or the hit before still ringing is not the start.
BACKGROUND_MARGIN = 1.5
BACKGROUND_SPAN_S = 0.1
#: After a hit, the bed reaches back no further than this before the valley: the hit before is
#: louder earlier on, and in a dense take (a breaking fence) the next hit comes within the span.
VALLEY_SPAN_S = 0.01
RISE_START_DB = 3.0
#: A hit's end is also no lower than the take's bed plus this (dB): over hum or noise the tail
#: ends where it sinks in. The bed is what sounds before the first hit (later ones may stand on
#: a ring still dying away); a take that starts with its first hit has none.
TAIL_FLOOR_DB = 6.0
#: `start="peak"`: walking back from the peak, the loudest transient's rise ends where the level
#: climbs this far (dB) over the lowest point passed: an earlier crack, not this one's rise.
#: Lower splits off softer earlier sounds, higher keeps more of a ragged rise.
PEAK_DIP_DB = 6.0
#: ... and its start moves back over a soft ramp in steps this long (s), while they are still
#: louder than at the dip.
RAMP_STEP_S = 0.0005
#: Which start `find_hits` gives: the first sound of the hit, or its loudest transient's onset.
START_MODES = ("first", "peak")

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


def _peak_onset(
    mag: npt.NDArray[np.float32],
    db: npt.NDArray[np.float64],
    hop: int,
    peak_frame: int,
    search: int,
    thr: float,
    first: int,
    sr: int,
) -> int:
    """The onset of the transient that holds `peak_frame`, the hit's loudest sample (of two near
    equal cracks, whichever holds it): walk the level back while it keeps falling (within PEAK_DIP_DB); where it climbs again, an earlier sound begins.
    The start is then the first sample after that dip over what sounds at the dip, moved back
    over a soft ramp (while the samples are still louder than at the dip, at most half a
    window), never before the dip. `first` (the hit's first sound) when there is no such dip."""
    top = min(peak_frame // hop, db.shape[0] - 1)
    floor_hop = max(0, search // hop)
    low_hop, low = top, float(db[top])
    for i in range(top - 1, floor_hop - 1, -1):
        if float(db[i]) < low:
            low_hop, low = i, float(db[i])
        elif float(db[i]) > low + PEAK_DIP_DB:
            break
    else:
        return first  # it rises from the bed: the first sound is this transient
    dip = low_hop * hop
    if dip <= first:
        return first
    half = round(sr * ENVELOPE_WINDOW_S / 2)
    at_dip = mag[max(0, dip - half) : dip]
    tail = float(np.max(at_dip)) if at_dip.size else 0.0
    floor = max(thr, tail * BACKGROUND_MARGIN)
    over = np.flatnonzero(mag[dip : peak_frame + 1] >= floor)
    if not over.size:
        return dip
    cut = dip + int(over[0])
    step, limit = max(1, round(sr * RAMP_STEP_S)), max(dip, cut - half)
    while cut - step >= limit and float(np.max(mag[cut - step : cut])) > tail:
        cut -= step
    return cut


def find_hits(
    audio: Audio,
    sr: int,
    min_gap_s: float,
    max_hits: int,
    start: str = "first",
) -> Hits:
    """The hits of `audio` in time order, at least `min_gap_s` apart: the loudest `max_hits`
    of them (still in time order); `count` is how many were found. Times are seconds from the
    start of `audio`; `start_s` and `end_s` are cut points on zero crossings. `start="peak"` starts each
    hit at its loudest transient's onset, leaving out earlier cracks of the same hit (they then
    belong to no hit: ends do not move)."""
    if start not in START_MODES:
        raise ValueError(f"start must be one of {START_MODES}, not {start!r}")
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
    # Silence either side, a rise window long: a sound trimmed to the hit is measured against it.
    silence = np.full(width, -200.0)
    floor_db = float(np.percentile(np.concatenate((silence, smooth, silence)), FLOOR_PERCENTILE))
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
    starts: list[int] = []  # the first sound of each hit: where the hit before ends
    shown: list[int] = []  # the start reported, per `start`
    beds: list[float] = []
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
        # and over the bed before it rises (noise, hum, or the hit before still ringing): back
        # from the peak to the last hop the averaged level is near its valley's.
        between = smooth[prev + 1 : p + 1]
        bed_top = float(np.min(between)) + RISE_START_DB
        near = np.flatnonzero(between <= bed_top)
        bed_end = (prev + 1 + int(near[-1])) * hop if near.size else lo_frame
        # ... and never past where the 5 ms level rises over it (the average is wider).
        quiet = np.flatnonzero(db[prev + 1 : p + 1] <= bed_top)
        bed_end = min(bed_end, (prev + 1 + int(quiet[-1])) * hop) if quiet.size else bed_end
        # The level's window is centred: it hears the attack half a window early.
        bed_end = max(0, bed_end - round(sr * ENVELOPE_WINDOW_S / 2))
        span = max(hop, round(sr * BACKGROUND_SPAN_S))
        if n:
            bed_from = max(bed_end - span, lo_frame - round(sr * VALLEY_SPAN_S))
            if bed_end <= bed_from:  # the valley is at the rise: the ring just before it
                bed_end = lo_frame
        else:
            bed_from = max(bed_end - span, 0)
        behind = mag[bed_from:bed_end]
        if n == 0 and float(db[low]) > floor_db + PROMINENCE_DB:
            behind = mag[:0]  # loud from the first sample: the hit starts with the sound
        background = float(np.max(behind)) * BACKGROUND_MARGIN if behind.size else 0.0
        beds.append(float(np.sqrt(np.mean(np.square(behind)))) if behind.size else 0.0)
        thr = max(mag[peak_frame] * 10.0 ** (-START_DROP_DB / 20.0), background)
        # Searched from the bed on: before it, the background was not measured.
        search = min(max(lo_frame, bed_from), peak_frame)
        rise = mag[search : peak_frame + 1]
        over = np.flatnonzero(rise >= thr)
        # A hit that never clears its bed (a crunch inside a crunch) starts where its level
        # leaves the bed: a little bed before the attack, never a cut into it.
        first = search + int(over[0]) if over.size else min(max(bed_end, search), peak_frame)
        starts.append(_zero_back(mono, first, reach))
        shown.append(
            _peak_onset(mag, db, hop, peak_frame, search, thr, starts[-1], sr)
            if start == "peak"
            else starts[-1]
        )
        # On a zero crossing, and never before the hit's first sound.
        shown[-1] = max(starts[-1], _zero_back(mono, shown[-1], reach))
    tail_floor = (beds[0] if beds else 0.0) * 10.0 ** (TAIL_FLOOR_DB / 20.0)
    for n, p in enumerate(peaks):
        nxt_start = starts[n + 1] if n + 1 < len(starts) else frames
        # Up to half a window before the hop the next hit starts in: the centred window sees
        # its attack that early, and its attack is not this tail.
        nxt_hop = min(level.shape[0], max(p + 1, nxt_start // hop - margin))
        after = level[p:nxt_hop]
        tail_level = min(float(level[p]), max(float(level[p]) * tail_ratio, tail_floor))
        above = np.flatnonzero(after >= tail_level)
        last_hop = p + int(above[-1]) if above.size else p
        tail_cut = last_hop + 1 >= nxt_hop and (nxt_hop < level.shape[0] or nxt_start >= frames)
        end = nxt_start if tail_cut else min(nxt_start, (last_hop + 1) * hop)
        if not tail_cut:
            end = _zero_near(mono, end, reach, nxt_start)
        cut_in = shown[n]
        seg = mag[cut_in : max(cut_in + 1, min(end, (p + 1) * hop))]
        peak_frame = cut_in + int(np.argmax(seg)) if seg.size else cut_in
        rise = level[max(0, cut_in // hop) : p + 1]
        low_i = int(np.argmax(rise >= ATTACK_LOW_SHARE * level[p])) if rise.size else 0
        high_i = int(np.argmax(rise >= ATTACK_HIGH_SHARE * level[p])) if rise.size else 0
        peak_amp = float(mag[peak_frame]) if frames else 0.0
        out.append(
            Hit(
                start_s=round(cut_in / sr, 6),
                peak_s=round(peak_frame / sr, 6),
                end_s=round(float(end) / sr, 6),
                peak_dbfs=round(20.0 * math.log10(peak_amp), 2) + 0.0 if peak_amp > 0 else -120.0,
                attack_s=round((high_i - low_i) * hop_s, 4),
                tail_s=round(max(0.0, end / sr - float(p + 0.5) * hop_s), 4),
                tail_cut=bool(tail_cut),
            )
        )
    if count > max_hits:
        loudest_first = sorted(range(count), key=lambda i: out[i].peak_dbfs, reverse=True)
        out = [out[i] for i in sorted(loudest_first[:max_hits])]
    return Hits(count=count, hits=out)
