"""The loop bake, its seam view and seam metrics (ADR 0004, ADR 0029): one implementation for the
Studio's Loop page (POST /api/fx/loop), the CLI and MCP (`loop_write`).

A loop is a region [start, end) of a sound and a crossfade of `fade` frames. The baked loop is a
buffer that repeats seamlessly: every frame of it plays once per cycle, and its wrap continues
the source. Three placements of the crossfade exist:

- **pre:** the last `fade` frames blend the loop's tail [end-fade, end) with the frames before
  the start, [start-fade, start). The wrap then runs into `start` as the source does. Needs room
  before the start.
- **post:** the first `fade` frames blend [start, start+fade) with the frames after the end,
  [end, end+fade). The wrap runs from end-1 into end as the source does. Needs room after the end.
- **head** (internal): no audio outside the loop. The loop's own head [start, start+fade) is the
  fade-in material for its tail, and the buffer starts after it, at start+fade: the loop comes out
  one crossfade shorter, and the crossfade is at most half the region.

`auto` takes pre, then post, then head, the first the sound has room for; a placement without
room falls back the same way.

The crossfade adapts to the sound (ADR 0041). The two sides are first brought into phase by moving
the point that sets the side fading in (`align`), then blended with gains set per frequency band
from how alike the sides are there (`_adaptive`), so the level holds through the seam. The fixed
gain curves stay as a testing override and skip both.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import numpy.typing as npt
from scipy import fft, ndimage

from .dsp import (
    Audio,
    encode_audio,
    fade_in_gain,
    fade_out_gain,
    js_round,
    ms_to_samples,
    snap_to_zero_crossing,
)
from .loop_spec import LoopCurve, LoopSpec, Placement

Resolved = Literal["pre", "post", "head"]

#: How far a loop point moves to reach a rising zero crossing, in frames.
SNAP_REACH = 4096
#: The seam view shows this much of each side of the wrap (ms), at least SEAM_VIEW_MIN frames.
SEAM_VIEW_MS = 25.0
SEAM_VIEW_MIN = 64
#: The seam score's energy match compares this much (ms) on each side of the wrap, at least
#: SEAM_ENERGY_MIN frames and at most a quarter of the loop.
SEAM_ENERGY_MS = 50.0
SEAM_ENERGY_MIN = 32
#: The crossfade overview sent while loop points move: at most this many min/max blocks.
OVERVIEW_BLOCKS = 2048

#: Aligning moves a loop point at most this far (ms) to bring the crossfade's sides into phase.
SEAM_ALIGN_MS = 25.0
#: It moves only to where the sides correlate at least this well, and at least ALIGN_MIN_GAIN
#: better than where the point is.
ALIGN_MIN_RHO = 0.5
ALIGN_MIN_GAIN = 0.1
#: Peaks this close to the best correlation count as equal, and the nearest one is taken: a
#: periodic sound has one per period.
ALIGN_TIE = 0.02

#: The adaptive blend's analysis window in frames at 48 kHz (scaled to the sample rate). A shorter
#: crossfade halves it, down to BLEND_MIN_WINDOW frames; below that one gain covers all bands.
BLEND_WINDOW = 2048
BLEND_MIN_WINDOW = 256
#: Levels and likeness per band are averaged over this much time (ms) and this many bands.
BLEND_SMOOTH_MS = 80.0
BLEND_SMOOTH_BINS = 3
#: Sides more out of phase than this count as this much, and the make-up gain for a band's
#: cancellation is at most BLEND_MAX_BOOST (a factor).
RHO_FLOOR = -0.8
BLEND_MAX_BOOST = 4.0
#: Analysis windows blended at a time: bounds the memory a long crossfade takes.
BLEND_BLOCK = 256

#: The level through the crossfade is read over this long (ms), at least 1/LEVEL_WINDOWS of it.
LEVEL_WINDOW_MS = 20.0
LEVEL_WINDOWS = 8
#: Stretches expected below this (dBFS) do not count.
LEVEL_FLOOR_DB = -50.0
#: A deviation up to the dead zone (dB) costs nothing; LEVEL_SPAN_DB beyond it scores 0.
LEVEL_DEADZONE_DB = 1.0
LEVEL_SPAN_DB = 5.0


@dataclass(frozen=True)
class LoopLayout:
    """How a region bakes: the placement used, the crossfade, and the baked buffer's place."""

    start: int
    end: int
    mode: Resolved
    fade: int
    #: Frames between `start` and the baked buffer's first frame: the crossfade for head, else 0.
    #: A playback position p in the loop is frame start + head_skip + p of the sound.
    head_skip: int
    #: Frames in the baked buffer.
    length: int

    @property
    def fade_at_head(self) -> bool:
        """The crossfade sits at the buffer's start (post), not its end."""
        return self.mode == "post"

    @property
    def crossfade_at(self) -> int:
        """Where the crossfade sits in the sound, as the Studio shows it: after the start for
        post, else before the end."""
        return self.start if self.mode == "post" else self.end - self.fade


@dataclass(frozen=True)
class SeamMetrics:
    #: Absolute sample jump at the wrap (0: continuous).
    step_delta: float
    #: How well the slope carries across the wrap, in [0, 1].
    slope_continuity: float
    #: How alike the level is just before and just after the wrap, in [0, 1].
    energy_match: float
    #: How well the level holds through the crossfade, in [0, 1] (1 without one).
    level_continuity: float
    #: The crossfade's largest departure (dB) from the level its two sides call for.
    level_dev_db: float
    #: All of them in one, in [0, 1].
    seam_score: float


def fits(mode: Resolved, start: int, end: int, fade: int, length: int) -> bool:
    """Whether `mode` has the audio its crossfade needs."""
    if mode == "pre":
        return start - fade >= 0
    if mode == "post":
        return end + fade <= length
    return True


def asked_fade(layout: LoopLayout, spec: LoopSpec, sample_rate: int) -> int:
    """The crossfade asked for, in frames, at most the region (before head's halving)."""
    return max(0, min(ms_to_samples(spec.fade_ms, sample_rate), layout.end - layout.start))


def room(layout: LoopLayout, spec: LoopSpec, sample_rate: int, length: int) -> dict[str, bool]:
    """Whether pre and post have room for the crossfade asked for, at the layout's points."""
    fade = asked_fade(layout, spec, sample_rate)
    return {m: fits(m, layout.start, layout.end, fade, length) for m in ("pre", "post")}


def clamp_region(start: float, end: float, length: int) -> tuple[int, int]:
    """Whole frames, with at least two frames of loop inside a sound `length` long."""
    s = max(0, min(math.floor(start), length - 2))
    e = max(s + 2, min(math.floor(end), length))
    return s, e


def snap_point(channel: npt.NDArray[np.floating], position: float) -> int:
    """A loop point moved onto the nearest rising zero crossing within SNAP_REACH."""
    return snap_to_zero_crossing(channel, position, SNAP_REACH, "rising")


def snap_region(channel: npt.NDArray[np.floating], start: float, end: float) -> tuple[float, float]:
    """Both loop points moved onto the nearest rising zero crossing within SNAP_REACH. A point on
    the sound's own start or end stays there, and when snapping would leave less than two frames
    of loop (both points on one crossing) the points stay as they were."""
    length = len(channel)
    s = start if start <= 0 else snap_point(channel, start)
    e = end if end >= length else snap_point(channel, end)
    return (s, e) if e - s >= 2 else (start, end)


def loop_layout(
    start: int, end: int, fade_frames: int, placement: Placement, length: int
) -> LoopLayout:
    """The layout `bake` uses for [start, end) of a sound `length` frames long."""
    region = end - start
    fade = max(0, min(int(fade_frames), region))
    order: list[Resolved] = (
        ["pre", "post", "head"] if placement == "auto" else [placement, "pre", "post", "head"]
    )
    mode: Resolved = next((m for m in order if fits(m, start, end, fade, length)), "head")
    if mode == "head":
        # An internal crossfade takes its fade-in from inside the region: at most half of it.
        fade = min(fade, region // 2)
    head_skip = fade if mode == "head" else 0
    return LoopLayout(start, end, mode, fade, head_skip, region - head_skip)


def layout_for(
    audio: Audio,
    sample_rate: int,
    start: float,
    end: float,
    spec: LoopSpec,
    snap: bool,
    align: bool = False,
) -> LoopLayout:
    """The layout of a loop the user asked for: points snapped when asked, clamped, then with
    `align` moved to bring the crossfade's sides into phase (a fixed curve never does)."""
    length = int(audio.shape[1])
    if length < 2:
        raise ValueError("The sound is too short to loop.")
    if snap:
        start, end = snap_region(audio[0], start, end)
    s, e = clamp_region(start, end, length)
    fade = ms_to_samples(spec.fade_ms, sample_rate)
    layout = loop_layout(s, e, fade, spec.placement, length)
    if not align or spec.curve != "adaptive" or layout.fade == 0:
        return layout

    def moved(lag: int) -> LoopLayout | None:
        """The layout with the point that sets the side fading in `lag` frames on."""
        a, b = (s, e + lag) if layout.mode == "post" else (s + lag, e)
        if a < 0 or b > length or b - a < 2:
            return None
        return loop_layout(a, b, fade, spec.placement, length)

    def reach(sign: int) -> int:
        """How far that point can go that way with the placement still the same. Every limit is
        one-sided, so what fits is one range around where it is now."""
        lo, hi = 0, ms_to_samples(SEAM_ALIGN_MS, sample_rate)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            there = moved(sign * mid)
            if there is not None and there.mode == layout.mode:
                lo = mid
            else:
                hi = mid - 1
        return lo

    return moved(alignment(audio, layout, reach(-1), reach(1))) or layout


def crossfade_sides(layout: LoopLayout) -> tuple[int, int]:
    """Where the crossfade's side fading out and its side fading in start in the sound."""
    s, e, f = layout.start, layout.end, layout.fade
    if layout.mode == "post":
        return e, s
    return e - f, (s - f if layout.mode == "pre" else s)


def alignment(audio: Audio, layout: LoopLayout, back: int, ahead: int) -> int:
    """How far to move the point that sets the side fading in, from `back` frames earlier to
    `ahead` later, so the crossfade's sides are in phase; 0 when no move helps enough."""
    f = layout.fade
    out_at, in_at = crossfade_sides(layout)
    # Moving the end (post) slides the side after it; moving the start slides the other one.
    still_at, slide_at = (in_at, out_at) if layout.mode == "post" else (out_at, in_at)
    back = min(back, slide_at)
    ahead = min(ahead, int(audio.shape[1]) - slide_at - f)
    if back + ahead <= 0:
        return 0
    still = audio[:, still_at : still_at + f].astype(np.float64)
    slide = audio[:, slide_at - back : slide_at + ahead + f].astype(np.float64)
    size = fft.next_fast_len(slide.shape[1], real=True)
    spectrum = np.sum(fft.rfft(slide, size) * np.conj(fft.rfft(still, size)), axis=0)
    cross = fft.irfft(spectrum, size)[: back + ahead + 1]
    total = np.concatenate(([0.0], np.cumsum(np.sum(slide**2, axis=0))))
    power = (total[f:] - total[:-f]) * float(np.sum(still**2))
    if float(np.max(power)) <= 1e-12:
        return 0
    rho = cross / np.sqrt(np.maximum(power, 1e-12))
    best = float(rho.max())
    if best < ALIGN_MIN_RHO or best < float(rho[back]) + ALIGN_MIN_GAIN:
        return 0
    walled = np.concatenate(([-np.inf], rho, [-np.inf]))
    peak = (rho >= walled[:-2]) & (rho >= walled[2:]) & (rho >= best - ALIGN_TIE)
    lags = np.flatnonzero(peak) - back
    return int(lags[np.argmin(np.abs(lags))])


def crossfade(audio: Audio, layout: LoopLayout, curve: LoopCurve, sample_rate: int) -> Audio:
    """The baked crossfade, `layout.fade` frames; the bake functions below place it."""
    f = layout.fade
    if f == 0:
        return np.zeros((audio.shape[0], 0), dtype=np.float32)
    if curve == "adaptive":
        return _adaptive(audio, layout, sample_rate)
    out_at, in_at = crossfade_sides(layout)
    t = _mid_frames(f)
    mixed = audio[:, out_at : out_at + f].astype(np.float64) * fade_out_gain(curve, t) + audio[
        :, in_at : in_at + f
    ].astype(np.float64) * fade_in_gain(curve, t)
    return mixed.astype(np.float32)


def _mid_frames(fade: int) -> npt.NDArray[np.float64]:
    """Each frame's place in the crossfade: mid-frame, so strictly inside (0, 1) at the edges."""
    return (np.arange(fade, dtype=np.float64) + 0.5) / fade


def blend_gains(
    t: npt.NDArray[np.float64],
    pa: npt.NDArray[np.float64],
    pb: npt.NDArray[np.float64],
    cross: npt.NDArray[np.float64],
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """The gains of the sides fading out and in at `t`, from their powers and in-phase cross
    power: a linear crossfade, made up to the level between the two sides that its place calls
    for. In-phase sides get plain linear gains, unrelated ones equal-power."""
    # A running average can leave a hair below zero where there is no sound.
    pa, pb = np.maximum(pa, 0.0), np.maximum(pb, 0.0)
    both = np.sqrt(pa * pb)
    rho = np.clip(cross / np.maximum(both, 1e-30), RHO_FLOOR, 1.0)
    target = (1 - t) * pa + t * pb
    got = (1 - t) ** 2 * pa + t**2 * pb + 2 * t * (1 - t) * rho * both
    ratio = np.divide(target, got, out=np.ones_like(got), where=got > 1e-30)
    n = np.minimum(np.sqrt(ratio), BLEND_MAX_BOOST)
    return (1 - t) * n, t * n


def blend_window(fade: int, sample_rate: int) -> int:
    """The adaptive blend's window (a power of two, at most the crossfade), or 0 when the
    crossfade is shorter than the smallest."""
    window = max(BLEND_MIN_WINDOW, 1 << js_round(math.log2(BLEND_WINDOW * sample_rate / 48000)))
    while window > fade and window > BLEND_MIN_WINDOW:
        window //= 2
    return window if window <= fade else 0


def _padded(audio: Audio, lo: int, hi: int) -> npt.NDArray[np.float64]:
    """Frames [lo, hi) of the sound, silent where it has none."""
    a, b = max(0, lo), min(int(audio.shape[1]), hi)
    out = np.zeros((audio.shape[0], hi - lo), dtype=np.float64)
    if b > a:
        out[:, a - lo : b - lo] = audio[:, a:b]
    return out


def _adaptive(audio: Audio, layout: LoopLayout, sample_rate: int) -> Audio:
    """The crossfade blended per frequency band (`blend_gains`), one gain set for all channels."""
    f = layout.fade
    out_at, in_at = crossfade_sides(layout)
    a = audio[:, out_at : out_at + f].astype(np.float64)
    b = audio[:, in_at : in_at + f].astype(np.float64)
    ramp = _mid_frames(f)
    window = blend_window(f, sample_rate)
    if window == 0:
        pa, pb, cross = (np.atleast_1d(np.sum(p)) for p in (a * a, b * b, a * b))
        g_out, g_in = blend_gains(ramp, pa, pb, cross)
        return (a * g_out + b * g_in).astype(np.float32)

    # The window runs past both ends of the crossfade, over the audio around it.
    hop = window // 4
    count = math.ceil(f / hop) + 3
    starts = np.arange(count) * hop - 3 * hop
    t = np.clip((starts + window / 2) / f, 0.0, 1.0)
    shape = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(window) / window)
    around = max(1, js_round(sample_rate * BLEND_SMOOTH_MS / 1000 / hop)) // 2
    mixed = np.zeros((audio.shape[0], (count - 1) * hop + window), dtype=np.float64)
    for first in range(0, count, BLEND_BLOCK):
        last = min(count, first + BLEND_BLOCK)
        # Enough windows on each side that the averages do not depend on the blocks.
        lo, hi = max(0, first - around), min(count, last + around)
        span = (int(starts[lo]), int(starts[hi - 1]) + window)
        sides = []
        for at in (out_at, in_at):
            x = _padded(audio, at + span[0], at + span[1])
            frames = np.lib.stride_tricks.sliding_window_view(x, window, axis=1)[:, ::hop]
            sides.append(fft.rfft(frames * shape, axis=2))
        sa, sb = sides
        pa, pb, cross = (
            ndimage.uniform_filter(p, (2 * around + 1, BLEND_SMOOTH_BINS), mode="nearest")
            for p in (
                np.sum(sa.real**2 + sa.imag**2, axis=0),
                np.sum(sb.real**2 + sb.imag**2, axis=0),
                np.sum(sa.real * sb.real + sa.imag * sb.imag, axis=0),
            )
        )
        g_out, g_in = blend_gains(t[lo:hi, None], pa, pb, cross)
        blended = fft.irfft(sa * g_out + sb * g_in, window, axis=2) * shape
        for i in range(first, last):
            mixed[:, i * hop : i * hop + window] += blended[:, i - lo]
    # Squared Hann windows a quarter apart add up to 1.5.
    out = mixed[:, 3 * hop : 3 * hop + f] / 1.5
    # Windows reaching over an edge blend a little too early there: run in from the side itself,
    # so the crossfade meets the audio around it without a step.
    edge = (np.arange(hop) + 0.5) / hop
    out[:, :hop] = a[:, :hop] * (1 - edge) + out[:, :hop] * edge
    out[:, f - hop :] = b[:, f - hop :] * edge + out[:, f - hop :] * (1 - edge)
    return out.astype(np.float32)


def level_deviation(audio: Audio, layout: LoopLayout, faded: Audio, sample_rate: int) -> float:
    """How far (dB, signed) the baked crossfade `faded` strays at worst from the level its two
    sides call for: their powers mixed by the place in the crossfade."""
    f = layout.fade
    if f == 0:
        return 0.0
    out_at, in_at = crossfade_sides(layout)
    t = _mid_frames(f)

    def power(x: Audio) -> npt.NDArray[np.float64]:
        return np.asarray(np.mean(x.astype(np.float64) ** 2, axis=0), dtype=np.float64)

    due = (1 - t) * power(audio[:, out_at : out_at + f]) + t * power(audio[:, in_at : in_at + f])
    win = max(ms_to_samples(LEVEL_WINDOW_MS, sample_rate), f // LEVEL_WINDOWS, 1)
    win = min(win, f)

    def smooth(p: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        total = np.concatenate(([0.0], np.cumsum(p)))
        return np.maximum(total[win:] - total[:-win], 0.0) / win

    expected, got = smooth(due), smooth(power(faded))
    heard = expected >= 10 ** (LEVEL_FLOOR_DB / 10)
    if not heard.any():
        return 0.0
    dev = 10 * np.log10(np.maximum(got[heard], 1e-12) / expected[heard])
    return float(dev[np.argmax(np.abs(dev))])


def bake(audio: Audio, layout: LoopLayout, faded: Audio) -> Audio:
    """The loop as a buffer that repeats seamlessly, with `faded` its `crossfade`."""
    return bake_range(audio, layout, faded, 0, layout.length)


def bake_range(audio: Audio, layout: LoopLayout, faded: Audio, lo: int, hi: int) -> Audio:
    """Frames [lo, hi) of the baked loop, made without baking the rest."""
    f, n = layout.fade, layout.length
    lo, hi = max(0, lo), min(n, hi)
    first = layout.start + layout.head_skip
    out = audio[:, first + lo : first + max(lo, hi)].astype(np.float32, copy=True)
    # The crossfade's frames in the baked loop, and the part of them inside [lo, hi).
    at = 0 if layout.mode == "post" else n - f
    qa, qb = max(lo, at) - at, min(hi, at + f) - at
    if qa < qb:
        out[:, at + qa - lo : at + qb - lo] = faded[:, qa:qb]
    return out


@dataclass(frozen=True)
class BakedEdges:
    """The first and last frames of a baked loop (equally many; the whole loop when short):
    all the seam view, the metrics and the crossfade need."""

    head: Audio
    tail: Audio
    length: int

    @staticmethod
    def of(baked: Audio) -> BakedEdges:
        return BakedEdges(baked, baked, int(baked.shape[1]))


def edge_frames(layout: LoopLayout, sample_rate: int) -> int:
    """How many frames at each end of the loop the seam view, metrics and crossfade read."""
    view = max(SEAM_VIEW_MIN, js_round(sample_rate * SEAM_VIEW_MS / 1000))
    energy = max(SEAM_ENERGY_MIN, js_round(sample_rate * SEAM_ENERGY_MS / 1000))
    return max(layout.fade, view, energy, 2)


def bake_edges(audio: Audio, layout: LoopLayout, faded: Audio, sample_rate: int) -> BakedEdges:
    """The baked loop's edges, without baking its middle."""
    k = edge_frames(layout, sample_rate)
    n = layout.length
    if 2 * k >= n:
        return BakedEdges.of(bake(audio, layout, faded))
    return BakedEdges(
        bake_range(audio, layout, faded, 0, k), bake_range(audio, layout, faded, n - k, n), n
    )


def seam_metrics(edges: BakedEdges, sample_rate: int, level_dev_db: float = 0.0) -> SeamMetrics:
    """How smooth the baked loop's wrap (its last frame into its first) is, on channel 0, and
    how well its crossfade holds the level (`level_deviation`)."""
    level = _unit(1 - (abs(level_dev_db) - LEVEL_DEADZONE_DB) / LEVEL_SPAN_DB)
    n = edges.length
    if edges.head.shape[0] == 0 or n < 8:
        return SeamMetrics(0.0, 1.0, 1.0, level, level_dev_db, level)
    head = edges.head[0].astype(np.float64)
    tail = edges.tail[0].astype(np.float64)
    step = abs(head[0] - tail[-1])
    slope_tail = tail[-1] - tail[-2]
    slope_wrap = head[0] - tail[-1]
    slope_head = head[1] - head[0]
    slope_jump = (abs(slope_wrap - slope_tail) + abs(slope_head - slope_wrap)) / 2
    slope = _unit(1 - slope_jump * 6)

    win = min(n // 4, max(SEAM_ENERGY_MIN, js_round(sample_rate * SEAM_ENERGY_MS / 1000)))
    rms_tail = math.sqrt(float(np.sum(tail[len(tail) - win :] ** 2)) / max(1, win)) if win else 0.0
    rms_head = math.sqrt(float(np.sum(head[:win] ** 2)) / max(1, win)) if win else 0.0
    loudest = max(rms_tail, rms_head, 1e-6)
    energy = 1.0 if loudest < 1e-4 else min(rms_tail, rms_head) / loudest

    score = _unit(_unit(1 - step * 4) * 0.45 + slope * 0.25 + energy * 0.3)
    return SeamMetrics(float(step), slope, energy, level, level_dev_db, score * level)


def _unit(x: float) -> float:
    return float(max(0.0, min(1.0, x)))


def seam_view(
    edges: BakedEdges, sample_rate: int
) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.float32]]:
    """Channel 0 on both sides of the wrap: the loop's last frames and its first, equally many."""
    n = edges.length
    if edges.head.shape[0] == 0 or n < 8:
        empty = np.zeros(0, dtype=np.float32)
        return empty, empty
    half = min(n // 2, max(SEAM_VIEW_MIN, js_round(sample_rate * SEAM_VIEW_MS / 1000)))
    tail = edges.tail[0]
    return (
        np.ascontiguousarray(tail[len(tail) - half :], dtype=np.float32),
        np.ascontiguousarray(edges.head[0][:half], dtype=np.float32),
    )


def crossfade_part(edges: BakedEdges, layout: LoopLayout) -> Audio:
    """The baked crossfade, which the Studio draws over the sound at `layout.crossfade_at`."""
    f = layout.fade
    if f == 0:
        return edges.head[:, :0]
    return edges.head[:, :f] if layout.fade_at_head else edges.tail[:, edges.tail.shape[1] - f :]


def overview(part: Audio, blocks: int = OVERVIEW_BLOCKS) -> tuple[int, Audio, Audio]:
    """Each channel's min and max per block of `part`, with at most `blocks` blocks: the block
    size, the mins and the maxs. A block of 1 is the audio itself."""
    frames = int(part.shape[1])
    block = max(1, math.ceil(frames / blocks)) if frames else 1
    if block == 1:
        return 1, part, part
    count = math.ceil(frames / block)
    padded = np.pad(part, ((0, 0), (0, count * block - frames)), mode="edge")
    shaped = padded.reshape(part.shape[0], count, block)
    return block, shaped.min(axis=2), shaped.max(axis=2)


def loop_answer(
    audio: Audio,
    sample_rate: int,
    layout: LoopLayout,
    spec: LoopSpec,
    with_audio: bool,
    fmt: Literal["f32", "i16"],
) -> bytes:
    """The body POST /api/fx/loop answers with (laid out in backend/fx/routes.py): the loop of
    `audio` that `layout` describes, its seam view and metrics, the baked crossfade's overview,
    and with `with_audio` the baked loop in `fmt`."""
    frames = int(audio.shape[1])
    # A view needs only the loop's edges; the whole loop is baked when it is sent.
    faded = crossfade(audio, layout, spec.curve, sample_rate)
    baked = bake(audio, layout, faded) if with_audio else None
    edges = (
        BakedEdges.of(baked) if baked is not None else bake_edges(audio, layout, faded, sample_rate)
    )
    metrics = seam_metrics(edges, sample_rate, level_deviation(audio, layout, faded, sample_rate))
    tail, head = seam_view(edges, sample_rate)
    block, mins, maxs = overview(crossfade_part(edges, layout))
    parts = [
        tail.astype("<f4").tobytes(),
        head.astype("<f4").tobytes(),
        np.ascontiguousarray(mins, dtype="<f4").tobytes(),
        np.ascontiguousarray(maxs, dtype="<f4").tobytes(),
    ]
    audio_head: dict[str, Any] | None = None
    if baked is not None:
        payload, scale = encode_audio(baked, fmt)
        parts.append(payload)
        audio_head = {"format": fmt, "scale": scale, "channels": int(baked.shape[0])}
    described = json.dumps(
        {
            "frames": frames,
            "sample_rate": sample_rate,
            "start": layout.start,
            "end": layout.end,
            "mode": layout.mode,
            "fade": layout.fade,
            "head_skip": layout.head_skip,
            "length": layout.length,
            "fade_at_head": layout.fade_at_head,
            "fits": room(layout, spec, sample_rate, frames),
            "metrics": {
                "step_delta": metrics.step_delta,
                "slope_continuity": metrics.slope_continuity,
                "energy_match": metrics.energy_match,
                "level_continuity": metrics.level_continuity,
                "level_dev_db": metrics.level_dev_db,
                "seam_score": metrics.seam_score,
            },
            "seam": {"frames": len(tail)},
            "overview": {
                "at": layout.crossfade_at,
                "frames": layout.fade,
                "block": block,
                "blocks": int(mins.shape[1]),
                "channels": int(mins.shape[0]),
            },
            "audio": audio_head,
        },
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return b"".join([len(described).to_bytes(4, "little"), described, *parts])
